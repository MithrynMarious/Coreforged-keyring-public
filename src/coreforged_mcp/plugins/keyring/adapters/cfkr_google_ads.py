"""Google Ads on the KeyRing: the four names, and where each one may go (KEYRING-220 S-70/S-71).

Each name is declared here once, with its service label, the one host it may be sent to,
where on that request it travels, and the check its value must pass before it is stored.
Intake binds a name by this table, never by how the name is spelled: a name that is not
listed here gets no Google Ads binding, whatever its prefix. S-72's google-ads route in
cfkr_server.py reads the same table, and puts each value only where its destination says.

This module holds names, hosts and checks. It never reads, prints or sends a value, and a
check's refusal says what was expected, never what was received. A retired name (RETIRED) is
refused by intake with its reason, and no CLI adapter may receive it.
"""
from __future__ import annotations

import hashlib
import json
import re
import unicodedata
import urllib.parse
from dataclasses import dataclass
from typing import Callable

SERVICE_ADS = "google-ads"
SERVICE_OAUTH = "google-oauth"

ADS_HOST = "googleads.googleapis.com"
TOKEN_HOST = "oauth2.googleapis.com"
# A google-ads request's endpoint is a path relative to this (S-72).
ADS_BASE = f"https://{ADS_HOST}/"

# The only Google Ads requests the KeyRing sends: (method, the path after the version), with the
# version a bare major one (ADS_VERSION, such as v25). All three only read. An agent can call
# the KeyRing's tool directly, so this list, not a plugin's, is what keeps a Google Ads request
# read-only. A later version widens it only alongside a human-gated write tool, never on its own.
ADS_READ_ONLY = frozenset({
    ("GET", "customers:listAccessibleCustomers"),
    ("POST", "customers/{customer_id}/googleAds:search"),
    ("POST", "customers/{login_customer_id}/googleAds:search"),
})
ADS_VERSION = re.compile(r"v[0-9]+")

# The OAuth installed-app flow (S-71). The client secret goes only to TOKEN_ENDPOINT, whose
# host must be the one the client is declared for (oauth_loopback refuses anything else).
AUTH_ENDPOINT = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_ENDPOINT = "https://oauth2.googleapis.com/token"
ADS_SCOPE = "https://www.googleapis.com/auth/adwords"
# offline: Google returns a refresh token. consent: it returns one on every run, not only the
# first, so a re-run always has a fresh token to replace the stored one with.
EXTRA_AUTH_PARAMS = (("access_type", "offline"), ("prompt", "consent"))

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
    Declared(LOGIN_CUSTOMER_ID, SERVICE_ADS, ADS_HOST,
             "the login-customer-id header, and the request path where {login_customer_id} stands",
             _customer_id("the manager (login) customer ID"), True,
             "the manager account's customer ID (10 digits)"),
    Declared(CUSTOMER_ID, SERVICE_ADS, ADS_HOST, "the request path where {customer_id} stands",
             _customer_id("the advertiser customer ID"), True,
             "the advertiser account's customer ID (10 digits)"),
    Declared(OAUTH_CLIENT, SERVICE_OAUTH, TOKEN_HOST, "the token endpoint's form body",
             _oauth_client, True, "the Desktop app OAuth client's JSON (one line)"),
    Declared(REFRESH_TOKEN, SERVICE_OAUTH, TOKEN_HOST, "the token endpoint's form body",
             _refresh_token, False, "the refresh token"),
)}


# Names that once had a declaration and were retired. Intake refuses each with its reason, and
# no CLI adapter may receive one (cfkr_declarations.py). A Google Ads request never sends a
# developer-token header.
RETIRED = {
    "cf-gads-developer-token": (
        "Google retired Google Ads developer tokens on 2026-09-09. The API ignores the "
        "developer-token header and a future major version will reject it; access levels now "
        "come from the Google Cloud project that owns the OAuth client "
        "(developers.google.com/google-ads/api/docs/api-policy/developer-token)"),
}


def declared(name: str) -> Declared | None:
    """The declaration for ``name``, exactly as spelled; None for any other name."""
    return DECLARED.get(name)


# --- Writes --------------------------------------------------------------------------------------
# The one Google Ads write the KeyRing sends: this route, for Paid Media Manager's principal only,
# with the buyer's approval for each real write (cfkr_server). The KeyRing parses the body against
# WRITE_KINDS and sends bytes it builds itself, so a field this table doesn't hold never reaches
# Google, under any spelling. The table grows one operation kind at a time, each with its tests.
ADS_WRITE = ("POST", "customers/{customer_id}/googleAds:mutate")
# The API versions a write goes at: the one Paid Media pins (its plugin.json's api_version). A read takes any
# major version (ADS_VERSION), but WRITE_KINDS is held for this one. A new version joins in a KeyRing release that
# checks the table against that version's reference, and Paid Media's gateway floor rises with it. Until then a write
# at any other version is refused before anything is read.
WRITE_VERSIONS = frozenset({"v25"})
WRITE_MAX_OPERATIONS = 500
WRITE_TEXT_MAX = 255
# Double quotes of every kind: the approval list quotes each string the caller wrote, and a quote
# inside one could close it early and make the rest read as a line of its own.
_QUOTES = frozenset('"“”„‟″＂')
_NEW_NAME = re.compile(r"customers/\{customer_id\}/([A-Za-z]+)/-([1-9][0-9]{0,8})")
# A resource ID. A criterion's is <campaign>~<criterion>, and a campaign asset's <campaign>~<asset>~<field type>.
_ID = r"[1-9][0-9]{0,18}(?:~[1-9][0-9]{0,18}(?:~(?:SITELINK|CALLOUT|STRUCTURED_SNIPPET))?)?"
_MADE_NAME = re.compile(r"customers/\{customer_id\}/([A-Za-z]+)/(" + _ID + ")")
_DONE_NAME = re.compile(r"customers/([0-9]{10})/([A-Za-z]+)/(" + _ID + ")")
_CONST_NAME = re.compile(r"([A-Za-z]+)/([1-9][0-9]{0,18})")
_CRITERION = re.compile(r"customers/\{customer_id\}/campaignCriteria/([1-9][0-9]{0,18})~[1-9][0-9]{0,18}")
_INT64_MAX = 2 ** 63 - 1


class WriteRefused(ValueError):
    """A write outside WRITE_KINDS: the ledger's reason, and a message that names the problem."""

    def __init__(self, reason: str, message: str):
        super().__init__(message)
        self.reason = reason


@dataclass(frozen=True)
class Field:
    """One field a create may set. kind: "text" (words the buyer reads in the approval list),
    "micros", "enum" or "bool" (each only from ``allowed``), "new" (this batch's temporary resource
    name in the kind's own collection), "ref" (a resource in ``collection``: one an earlier
    operation of this batch creates, by its temporary ID, or one the ledger made), "anyref" (the same, or any in the account), "const" (one of
    Google's ``collection`` constants), or "object" (an object of ``fields``, each checked the same way)."""
    kind: str
    allowed: tuple = ()
    required: bool = False
    collection: str = ""
    fields: dict | None = None
    item: "Field | None" = None  # a "list"'s items
    limits: tuple = ()  # a "list"'s fewest and most items, or a "text"'s fewest and most characters
    words: int = 0  # a "text"'s most words, or 0 for no limit
    utf8: bool = False  # a "text" Google counts in UTF-8 bytes: 1 to WRITE_TEXT_MAX of them, no space at either end


@dataclass(frozen=True)
class WriteKind:
    collection: str  # customers/{customer_id}/<collection>/<id>
    create: dict  # field name -> Field
    row: Callable[[dict], str]  # the approval list's line for one create
    title: Callable[[dict], str]  # how the approval list names one the ledger made, when it's removed
    result: str  # the key Google's answer gives each operation's result under
    gaql: str  # the resource as a query names it, for the read-back
    reads: tuple  # the fields the read-back asks for
    check: Callable[[dict, dict], "str | None"]  # what's wrong with a created one's read-back row, or None
    one_of: tuple = ()  # groups of fields of which a create sets exactly one
    vet: Callable[[dict], "str | None"] | None = None  # what's wrong across a create's fields, or None
    removable: bool = True  # False where Google Ads keeps what's made: an asset, whose link is removed instead
    sent: tuple = ()  # (field, value) pairs the KeyRing sends on every create of the kind, whatever the caller gave


def _money(micros: str) -> str:
    """Micros as an amount: 40000000 is 40.00, and 40005000 is 40.005."""
    whole, frac = divmod(int(micros), 1_000_000)
    return f"{whole}.{f'{frac:06d}'.rstrip('0').ljust(2, '0')}"


def _amount(micros, currency: str = "") -> str:
    """An amount as the approval list shows one: in the account's currency when Google gave it, as 40.00 USD."""
    return f"{_money(str(micros))} {currency}" if currency else _money(str(micros))


def _paused_check(create: dict, row: dict) -> str | None:
    return None if row.get("status") == "PAUSED" else f"status {row.get('status')}"


def _live_check(create: dict, row: dict) -> str | None:
    return "removed" if row.get("status") == "REMOVED" else None


def _bidding(c: dict, named) -> str:
    if "manualCpc" in c:
        return "manual CPC"
    if "targetSpend" in c:
        ceiling = c["targetSpend"].get("cpcBidCeilingMicros")
        return "maximize clicks" + (f", up to {named.money(ceiling)} a click" if ceiling else "")
    target = c["maximizeConversions"].get("targetCpaMicros")
    return "maximize conversions" + (f", aiming at {named.money(target)} a conversion" if target else "")


_NETWORKS = (("targetGoogleSearch", "Google Search"), ("targetSearchNetwork", "search partners"),
             ("targetContentNetwork", "the Display Network"))
_REACH = {"PRESENCE": "people in the targeted locations",
          "PRESENCE_OR_INTEREST": "people in, or interested in, the targeted locations"}


def _campaign_row(c: dict, named) -> str:
    networks = ", ".join(label for key, label in _NETWORKS if c["networkSettings"][key])
    return (f'Create the campaign "{c["name"]}": Search, paused, paid from {named(c["campaignBudget"])}. '
            f"Bidding: {_bidding(c, named)}. Networks: {networks}. "
            f"Reaches {_REACH[c['geoTargetTypeSetting']['positiveGeoTargetType']]}. "
            "Declares no EU political advertising.")


def _constant(value: str) -> str:
    return value.split("/", 1)[1]


def _criterion_row(c: dict, named) -> str:
    if "language" in c:
        return f"Target language {named.constant(c['language']['languageConstant'])} in {named(c['campaign'])}"
    where = named.constant(c["location"]["geoTargetConstant"])
    if c.get("negative"):
        return f"Exclude location {where} from {named(c['campaign'])}"
    return f"Target location {where} in {named(c['campaign'])}"


def _criterion_title(c: dict, named) -> str:
    if "language" in c:
        return f"language {named.constant(c['language']['languageConstant'])} in {named(c['campaign'])}"
    what = "the excluded location" if c.get("negative") else "location"
    return f"{what} {named.constant(c['location']['geoTargetConstant'])} in {named(c['campaign'])}"


def _criterion_vet(c: dict) -> str | None:
    return "a language can't be excluded" if "language" in c and c.get("negative") else None


_MATCH = {"EXACT": "exact", "PHRASE": "phrase", "BROAD": "broad"}


def _ad_group_row(c: dict, named) -> str:
    bid = f", with a default bid of {named.money(c['cpcBidMicros'])} a click" if c.get("cpcBidMicros") else ""
    return f'Create the ad group "{c["name"]}" in {named(c["campaign"])}, paused{bid}'


def _keyword_row(c: dict, named) -> str:
    bid = f", bid {named.money(c['cpcBidMicros'])} a click" if c.get("cpcBidMicros") else ""
    word = c["keyword"]
    return f'Add the keyword "{word["text"]}" ({_MATCH[word["matchType"]]} match) to {named(c["adGroup"])}, paused{bid}'


def _keyword_title(c: dict, named) -> str:
    word = c["keyword"]
    return f'the keyword "{word["text"]}" ({_MATCH[word["matchType"]]} match) in {named(c["adGroup"])}'


def _ad_row(c: dict, named) -> str:
    url, ad = c["ad"]["finalUrls"][0], c["ad"]["responsiveSearchAd"]
    paths = [ad[part] for part in ("path1", "path2") if ad.get(part)]
    shown = f", shown as {urllib.parse.urlsplit(url).hostname}/{'/'.join(paths)}" if paths else ""
    headlines = ", ".join(f'"{line["text"]}"' for line in ad["headlines"])
    descriptions = ", ".join(f'"{line["text"]}"' for line in ad["descriptions"])
    return (f"Create a responsive search ad in {named(c['adGroup'])}, paused, leading to {url}{shown}. "
            f"Headlines: {headlines}. Descriptions: {descriptions}")


def _ad_title(c: dict, named) -> str:
    return f"the responsive search ad to {c['ad']['finalUrls'][0]} in {named(c['adGroup'])}"


def _ad_vet(c: dict) -> str | None:
    ad = c["ad"]["responsiveSearchAd"]
    return "path2 needs path1" if "path2" in ad and "path1" not in ad else None


_SNIPPET_HEADERS = ("Amenities", "Brands", "Courses", "Degree programs", "Destinations", "Featured hotels",
                    "Insurance coverage", "Models", "Neighborhoods", "Services", "Shows", "Styles", "Types")
_ASSET_TYPES = {"sitelinkAsset": "SITELINK", "calloutAsset": "CALLOUT", "structuredSnippetAsset": "STRUCTURED_SNIPPET"}


def _asset_type(c: dict) -> str:
    return next(kind for key, kind in _ASSET_TYPES.items() if key in c)


def _asset_row(c: dict, named) -> str:
    if "sitelinkAsset" in c:
        site = c["sitelinkAsset"]
        lines = f', with the lines "{site["description1"]}" and "{site["description2"]}"' if "description1" in site else ""
        return f'Create the sitelink "{site["linkText"]}", leading to {c["finalUrls"][0]}{lines}'
    if "calloutAsset" in c:
        return f'Create the callout "{c["calloutAsset"]["calloutText"]}"'
    snippet = c["structuredSnippetAsset"]
    values = ", ".join(f'"{value}"' for value in snippet["values"])
    return f'Create the structured snippet "{snippet["header"]}": {values}'


def _asset_title(c: dict, named) -> str:
    if "sitelinkAsset" in c:
        return f'the sitelink "{c["sitelinkAsset"]["linkText"]}"'
    if "calloutAsset" in c:
        return f'the callout "{c["calloutAsset"]["calloutText"]}"'
    return f'the structured snippet "{c["structuredSnippetAsset"]["header"]}"'


def _asset_vet(c: dict) -> str | None:
    if "sitelinkAsset" not in c:
        return "only a sitelink takes a final URL" if "finalUrls" in c else None
    if "finalUrls" not in c:
        return "a sitelink needs its final URL"
    site = c["sitelinkAsset"]
    if ("description1" in site) != ("description2" in site):
        return "a sitelink's lines go in a pair: description1 and description2, or neither"
    return None


def _asset_check(create: dict, row: dict) -> str | None:
    return None if row.get("type") == _asset_type(create) else f"type {row.get('type')}"


def _negative_row(c: dict, named) -> str:
    word = c["keyword"]
    return f'Add the negative keyword "{word["text"]}" ({_MATCH[word["matchType"]]} match) to {named(c["sharedSet"])}'


def _negative_title(c: dict, named) -> str:
    word = c["keyword"]
    return f'the negative keyword "{word["text"]}" ({_MATCH[word["matchType"]]} match) in {named(c["sharedSet"])}'


def _list_check(create: dict, row: dict) -> str | None:
    if row.get("type") != "NEGATIVE_KEYWORDS":
        return f"type {row.get('type')}"
    return "removed" if row.get("status") == "REMOVED" else None


def _negative_check(create: dict, row: dict) -> str | None:
    return None if row.get("type") == "KEYWORD" else f"type {row.get('type')}"


def _budget_check(create: dict, row: dict) -> str | None:
    if row.get("status") == "REMOVED":
        return "removed"
    return None if str(row.get("amountMicros")) == create["amountMicros"] else "another amount"


# Each row and title is buyer text: the approval list the buyer says yes to.
WRITE_KINDS: dict[str, WriteKind] = {
    "campaignBudgetOperation": WriteKind(
        "campaignBudgets", {
            "resourceName": Field("new"),
            "name": Field("text", required=True, utf8=True),
            "amountMicros": Field("micros", required=True),
            "deliveryMethod": Field("enum", ("STANDARD",)),
            "period": Field("enum", ("DAILY",)),
            "explicitlyShared": Field("bool", (False,)),
        },
        row=lambda c, named: f'Create the budget "{c["name"]}": {named.money(c["amountMicros"])} a day on average',
        title=lambda c, named: f'the budget "{c["name"]}"',
        result="campaignBudgetResult", gaql="campaign_budget",
        reads=("resource_name", "amount_micros", "status"), check=_budget_check,
        # Google shares a budget whose create leaves explicitlyShared out ("Defaults to true if
        # unspecified in a create operation", CampaignBudget, Google Ads API v26's reference), and Paid
        # Media's budgets are never shared, so every create goes with false.
        sent=(("explicitlyShared", False),)),
    "campaignOperation": WriteKind(
        "campaigns", {
            "resourceName": Field("new"),
            "name": Field("text", required=True),
            "status": Field("enum", ("PAUSED",), required=True),
            "advertisingChannelType": Field("enum", ("SEARCH",), required=True),
            "campaignBudget": Field("ref", required=True, collection="campaignBudgets"),
            "networkSettings": Field("object", required=True, fields={
                "targetGoogleSearch": Field("bool", (True,), required=True),
                "targetSearchNetwork": Field("bool", (True, False), required=True),
                "targetContentNetwork": Field("bool", (True, False), required=True),
                "targetPartnerSearchNetwork": Field("bool", (False,), required=True)}),
            "manualCpc": Field("object", fields={}),
            "targetSpend": Field("object", fields={"cpcBidCeilingMicros": Field("micros")}),
            "maximizeConversions": Field("object", fields={"targetCpaMicros": Field("micros")}),
            "geoTargetTypeSetting": Field("object", required=True, fields={
                "positiveGeoTargetType": Field("enum", ("PRESENCE", "PRESENCE_OR_INTEREST"), required=True)}),
            "containsEuPoliticalAdvertising": Field("enum", ("DOES_NOT_CONTAIN_EU_POLITICAL_ADVERTISING",),
                                                    required=True),
        },
        row=_campaign_row, title=lambda c, named: f'the campaign "{c["name"]}"',
        result="campaignResult", gaql="campaign", reads=("resource_name", "status"), check=_paused_check,
        one_of=(("manualCpc", "targetSpend", "maximizeConversions"),)),
    "campaignCriterionOperation": WriteKind(
        "campaignCriteria", {
            "campaign": Field("ref", required=True, collection="campaigns"),
            "location": Field("object", fields={
                "geoTargetConstant": Field("const", required=True, collection="geoTargetConstants")}),
            "language": Field("object", fields={
                "languageConstant": Field("const", required=True, collection="languageConstants")}),
            "negative": Field("bool", (True, False)),
        },
        row=_criterion_row, title=_criterion_title, result="campaignCriterionResult", gaql="campaign_criterion",
        reads=("resource_name", "status"), check=_live_check, one_of=(("location", "language"),),
        vet=_criterion_vet),
    "adGroupOperation": WriteKind(
        "adGroups", {
            "resourceName": Field("new"),
            "name": Field("text", required=True, limits=(1, 254)),
            "campaign": Field("ref", required=True, collection="campaigns"),
            "status": Field("enum", ("PAUSED",), required=True),
            "type": Field("enum", ("SEARCH_STANDARD",), required=True),
            "cpcBidMicros": Field("micros"),
        },
        row=_ad_group_row, title=lambda c, named: f'the ad group "{c["name"]}"',
        result="adGroupResult", gaql="ad_group", reads=("resource_name", "status"), check=_paused_check),
    "adGroupCriterionOperation": WriteKind(
        "adGroupCriteria", {
            "adGroup": Field("ref", required=True, collection="adGroups"),
            "status": Field("enum", ("PAUSED",), required=True),
            "keyword": Field("object", required=True, fields={
                "text": Field("text", required=True, limits=(1, 80), words=10),
                "matchType": Field("enum", ("EXACT", "PHRASE", "BROAD"), required=True)}),
            "cpcBidMicros": Field("micros"),
        },
        row=_keyword_row, title=_keyword_title, result="adGroupCriterionResult", gaql="ad_group_criterion",
        reads=("resource_name", "status"), check=_paused_check),
    "adGroupAdOperation": WriteKind(
        "adGroupAds", {
            "adGroup": Field("ref", required=True, collection="adGroups"),
            "status": Field("enum", ("PAUSED",), required=True),
            "ad": Field("object", required=True, fields={
                "finalUrls": Field("list", required=True, item=Field("url"), limits=(1, 1)),
                "responsiveSearchAd": Field("object", required=True, fields={
                    "headlines": Field("list", required=True, limits=(3, 15), item=Field("object", fields={
                        "text": Field("text", required=True, limits=(1, 30))})),
                    "descriptions": Field("list", required=True, limits=(2, 4), item=Field("object", fields={
                        "text": Field("text", required=True, limits=(1, 90))})),
                    "path1": Field("text", limits=(1, 15)),
                    "path2": Field("text", limits=(1, 15)),
                })}),
        },
        row=_ad_row, title=_ad_title, result="adGroupAdResult", gaql="ad_group_ad",
        reads=("resource_name", "status"), check=_paused_check, vet=_ad_vet),
    "assetOperation": WriteKind(
        "assets", {
            "resourceName": Field("new"),
            "finalUrls": Field("list", item=Field("url"), limits=(1, 1)),
            "sitelinkAsset": Field("object", fields={
                "linkText": Field("text", required=True, limits=(1, 25)),
                "description1": Field("text", limits=(1, 35)),
                "description2": Field("text", limits=(1, 35))}),
            "calloutAsset": Field("object", fields={
                "calloutText": Field("text", required=True, limits=(1, 25))}),
            "structuredSnippetAsset": Field("object", fields={
                "header": Field("enum", _SNIPPET_HEADERS, required=True),
                "values": Field("list", required=True, item=Field("text", limits=(1, 25)), limits=(3, 10))}),
        },
        row=_asset_row, title=_asset_title, result="assetResult", gaql="asset", reads=("resource_name", "type"),
        check=_asset_check, one_of=(("sitelinkAsset", "calloutAsset", "structuredSnippetAsset"),), vet=_asset_vet,
        removable=False),
    "campaignAssetOperation": WriteKind(
        "campaignAssets", {
            "campaign": Field("ref", required=True, collection="campaigns"),
            "asset": Field("ref", required=True, collection="assets"),
            "fieldType": Field("enum", ("SITELINK", "CALLOUT", "STRUCTURED_SNIPPET"), required=True),
            "status": Field("enum", ("PAUSED",), required=True),
        },
        row=lambda c, named: f"Add {named(c['asset'])} to {named(c['campaign'])}, paused",
        title=lambda c, named: f"{named(c['asset'])} in {named(c['campaign'])}",
        result="campaignAssetResult", gaql="campaign_asset", reads=("resource_name", "status"), check=_paused_check),
    # The negative list (F-111): a shared set of negative keywords, which may attach to any campaign in the
    # account, the buyer's own and published ones included (his ruling 3). Its rows are marked when they
    # reach a published campaign at once (effects).
    "sharedSetOperation": WriteKind(
        "sharedSets", {
            "resourceName": Field("new"),
            "name": Field("text", required=True, utf8=True),
            "type": Field("enum", ("NEGATIVE_KEYWORDS",), required=True),
        },
        row=lambda c, named: f'Create the negative keyword list "{c["name"]}"',
        title=lambda c, named: f'the negative keyword list "{c["name"]}"',
        result="sharedSetResult", gaql="shared_set", reads=("resource_name", "type", "status"), check=_list_check),
    "sharedCriterionOperation": WriteKind(
        "sharedCriteria", {
            "sharedSet": Field("ref", required=True, collection="sharedSets"),
            "keyword": Field("object", required=True, fields={
                "text": Field("text", required=True, limits=(1, 80), words=10),
                "matchType": Field("enum", ("EXACT", "PHRASE", "BROAD"), required=True)}),
        },
        row=_negative_row, title=_negative_title, result="sharedCriterionResult", gaql="shared_criterion",
        reads=("resource_name", "type"), check=_negative_check),
    "campaignSharedSetOperation": WriteKind(
        "campaignSharedSets", {
            "campaign": Field("anyref", required=True, collection="campaigns"),
            "sharedSet": Field("ref", required=True, collection="sharedSets"),
        },
        row=lambda c, named: f"Attach {named(c['sharedSet'])} to {named(c['campaign'])}",
        title=lambda c, named: f"{named(c['sharedSet'])} on {named(c['campaign'])}",
        result="campaignSharedSetResult", gaql="campaign_shared_set", reads=("resource_name", "status"),
        check=_live_check),
}


def _text_problem(value: str) -> str | None:
    if not 1 <= len(value) <= WRITE_TEXT_MAX:
        return f"is 1 to {WRITE_TEXT_MAX} characters"
    for ch in value:
        if ch in _QUOTES:
            return "holds a double quote, which the approval list can't show inside its own quotes"
        if unicodedata.category(ch) in ("Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp"):
            return ("holds a line break, a control or formatting character (such as a direction mark "
                    "or a zero-width space), or a character with no meaning")
    return None


def _url_problem(value) -> str | None:
    """What's wrong with a final URL: it is an https:// address with a host, and holds no space, quote,
    control or formatting character, since the buyer reads it in the approval list."""
    if not (isinstance(value, str) and value.startswith("https://") and len(value) <= 2048):
        return "is an https:// address of at most 2048 characters"
    if any(ch.isspace() or ch in _QUOTES or unicodedata.category(ch) in ("Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp")
           for ch in value):
        return "holds a space, a quote, or a control or formatting character"
    if not urllib.parse.urlsplit(value).hostname:
        return "names no host"
    return None


def _micros(value) -> str | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        n = value
    elif isinstance(value, str) and value.isascii() and value.isdigit():
        n = int(value)
    else:
        return None
    return str(n) if 0 < n <= _INT64_MAX else None


def _field(where: str, kind: WriteKind, name: str, spec: Field, value):
    if spec.kind == "text":
        if not isinstance(value, str):
            raise WriteRefused("write_field", f"{where}: {name} is text.")
        if spec.limits and not spec.limits[0] <= len(value) <= spec.limits[1]:
            raise WriteRefused("write_text", f"{where}: {name} is {spec.limits[0]} to {spec.limits[1]} characters.")
        if spec.utf8 and not (1 <= len(value.encode("utf-8")) <= WRITE_TEXT_MAX and value == value.strip()):
            raise WriteRefused("write_text", f"{where}: {name} is 1 to {WRITE_TEXT_MAX} bytes in UTF-8, with no space "
                                             "at either end.")
        if spec.words and len(value.split()) > spec.words:
            raise WriteRefused("write_text", f"{where}: {name} is at most {spec.words} words.")
        problem = _text_problem(value)
        if problem:
            raise WriteRefused("write_text", f"{where}: {name} {problem}.")
        return value
    if spec.kind == "micros":
        micros = _micros(value)
        if micros is None:
            raise WriteRefused("write_field", f'{where}: {name} is a whole number of micros above 0, '
                                              'such as "40000000" for 40.00.')
        return micros
    if spec.kind == "enum":
        if not (isinstance(value, str) and value in spec.allowed):
            raise WriteRefused("write_field", f"{where}: {name} is {' or '.join(spec.allowed)}.")
        return value
    if spec.kind == "bool":
        if not (isinstance(value, bool) and value in spec.allowed):
            raise WriteRefused("write_field", f"{where}: {name} may only be "
                                              f"{' or '.join(str(v).lower() for v in spec.allowed)}.")
        return value
    if spec.kind in ("ref", "anyref"):
        hit = (_NEW_NAME.fullmatch(value) or _MADE_NAME.fullmatch(value)) if isinstance(value, str) else None
        if hit is None or hit.group(1) != spec.collection:
            whose = "any in this account" if spec.kind == "anyref" else "one Paid Media made"
            raise WriteRefused("write_field", f"{where}: {name} is customers/{{customer_id}}/{spec.collection}/-N, "
                                              f"made earlier in this batch, or /<id>, {whose}.")
        return value
    if spec.kind == "const":
        hit = _CONST_NAME.fullmatch(value) if isinstance(value, str) else None
        if hit is None or hit.group(1) != spec.collection:
            raise WriteRefused("write_field", f"{where}: {name} is {spec.collection}/<id>.")
        return value
    if spec.kind == "list":
        low, high = spec.limits
        if not (isinstance(value, list) and low <= len(value) <= high):
            raise WriteRefused("write_field", f"{where}: {name} is a list of {low} to {high}.")
        return [_field(where, kind, f"{name} {i + 1}", spec.item, item) for i, item in enumerate(value)]
    if spec.kind == "url":
        problem = _url_problem(value)
        if problem:
            raise WriteRefused("write_field", f"{where}: {name} {problem}.")
        return value
    if spec.kind == "object":
        if not isinstance(value, dict):
            raise WriteRefused("write_field", f"{where}: {name} is an object.")
        inner = spec.fields or {}
        if any(key not in inner for key in value):
            raise WriteRefused("write_field", f"{where}: {name} takes only {', '.join(sorted(inner)) or 'nothing'}.")
        missing = [key for key, sub in inner.items() if sub.required and key not in value]
        if missing:
            raise WriteRefused("write_field", f"{where}: {name} needs {', '.join(missing)}.")
        return {key: _field(f"{where}: {name}", kind, key, inner[key], sub) for key, sub in value.items()}
    # "new": this batch's temporary name for one of the kind's own collection.
    match = _NEW_NAME.fullmatch(value) if isinstance(value, str) else None
    if match is None or match.group(1) != kind.collection:
        raise WriteRefused("write_field", f"{where}: {name} is customers/{{customer_id}}/"
                                          f"{kind.collection}/-N, the new one's temporary ID.")
    return value


def _create(where: str, kind: WriteKind, fields) -> dict:
    if not isinstance(fields, dict):
        raise WriteRefused("write_field", f"{where}: create is an object.")
    if any(name not in kind.create for name in fields):
        raise WriteRefused("write_field", f"{where}: this create takes only {', '.join(sorted(kind.create))}.")
    missing = [name for name, spec in kind.create.items() if spec.required and name not in fields]
    if missing:
        raise WriteRefused("write_field", f"{where}: this create needs {', '.join(missing)}.")
    out = {name: _field(where, kind, name, kind.create[name], value) for name, value in fields.items()}
    for group in kind.one_of:
        if sum(name in out for name in group) != 1:
            raise WriteRefused("write_field", f"{where}: this create sets exactly one of {', '.join(group)}.")
    problem = kind.vet(out) if kind.vet else None
    if problem:
        raise WriteRefused("write_field", f"{where}: {problem}.")
    return out


def _operation(i: int, op) -> dict:
    where = f"operation {i + 1}"
    if not (isinstance(op, dict) and len(op) == 1):
        raise WriteRefused("write_operation", f"{where} holds exactly one operation, such as "
                                              "campaignBudgetOperation.")
    (key, inner), = op.items()
    kind = WRITE_KINDS.get(key)
    if kind is None:
        raise WriteRefused("write_operation", f"{where}: the KeyRing writes only these operations: "
                                              f"{', '.join(sorted(WRITE_KINDS))}.")
    if not (isinstance(inner, dict) and len(inner) == 1 and set(inner) <= {"create", "remove"}):
        raise WriteRefused("write_operation", f"{where}: the KeyRing creates (create) and removes what Paid "
                                              "Media made (remove); it makes no updates.")
    if "remove" in inner:
        if not kind.removable:
            raise WriteRefused("write_operation", f"{where}: Google Ads keeps an asset once it's made, so the "
                                                  "KeyRing removes its link (campaignAssetOperation) instead.")
        return {key: {"remove": _remove(where, kind, inner["remove"])}}
    return {key: {"create": _create(where, kind, inner["create"])}}


def _remove(where: str, kind: WriteKind, value) -> str:
    match = _MADE_NAME.fullmatch(value) if isinstance(value, str) else None
    if match is None or match.group(1) != kind.collection:
        raise WriteRefused("write_field", f"{where}: remove is customers/{{customer_id}}/{kind.collection}/<id>, "
                                          "one Paid Media made.")
    return value


def parse_write(body) -> tuple[list[dict], bool]:
    """(the operations as the KeyRing will send them, whether this is validate-only), or
    WriteRefused. Every key, kind, field and value must be one that WRITE_KINDS names."""
    if not isinstance(body, dict):
        raise WriteRefused("bad_body", "body is a JSON object.")
    if set(body) - {"mutateOperations", "validateOnly"}:
        raise WriteRefused("write_shape", "a Google Ads write takes only mutateOperations and "
                                          "validateOnly; the KeyRing sets everything else itself.")
    validate_only = body.get("validateOnly", False)
    if not isinstance(validate_only, bool):
        raise WriteRefused("write_shape", "validateOnly is true or false.")
    ops = body.get("mutateOperations")
    if not (isinstance(ops, list) and 0 < len(ops) <= WRITE_MAX_OPERATIONS):
        raise WriteRefused("write_shape", f"mutateOperations is a list of 1 to {WRITE_MAX_OPERATIONS} "
                                          "operations.")
    return [_operation(i, op) for i, op in enumerate(ops)], validate_only


def canonical(obj) -> bytes:
    """The one serialization for what is hashed and what is sent: sorted keys, no spaces, UTF-8."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def batch_hash(ops: list[dict]) -> str:
    """The batch's hash, over its operations as parse_write gave them, before an ID is filled in."""
    return hashlib.sha256(canonical({"mutateOperations": ops})).hexdigest()


def _filled(op: dict, customer_id: str) -> dict:
    (key, inner), = op.items()
    kind = WRITE_KINDS[key]
    if "remove" in inner:
        return {key: {"remove": inner["remove"].replace("{customer_id}", customer_id)}}
    create = {name: value.replace("{customer_id}", customer_id) if kind.create[name].kind in ("new", "ref", "anyref") else value
              for name, value in inner["create"].items()}
    return {key: {"create": {**dict(kind.sent), **create}}}


def write_body(ops: list[dict], customer_id: str, validate_only: bool) -> bytes:
    """The bytes the KeyRing sends: its own operations, the customer ID filled into resource names
    only, each kind's own sent fields (a budget goes unshared), partialFailure off so a batch goes
    whole or not at all, and validateOnly as given."""
    return canonical({"mutateOperations": [_filled(op, customer_id) for op in ops],
                      "partialFailure": False, "validateOnly": validate_only})


class _Names:
    """How the approval list names things. Called, it names a resource by its title. constant names one of
    Google's places or languages by the name Google gave it (``google_names``, from place_names and
    language_names), with its ID, or by its ID alone. money shows an amount in the account's currency."""

    def __init__(self, known: dict, google_names: dict, currency: str):
        self.known, self.google_names, self.currency = known, google_names, currency

    def __call__(self, name: str) -> str:
        return self.known.get(name, name)

    def constant(self, name: str) -> str:
        text = self.google_names.get(name)
        return f'"{text}" (ID {_constant(name)})' if text else _constant(name)

    def money(self, micros) -> str:
        return _amount(micros, self.currency)


def _named(ops: list[dict], titles: dict | None, shown: dict | None = None, google_names: dict | None = None,
           currency: str = ""):
    """(how the approval list names things, each operation's title). A create's title names what it points
    at by that thing's own title: from this batch, by temporary ID, or from the ledger (``titles``), and
    otherwise as Google showed it (``shown``, from effects)."""
    known = {**(shown or {}), **(titles or {})}
    named = _Names(known, google_names or {}, currency)
    each = []
    for op in ops:
        for key, inner in op.items():
            if "create" not in inner:
                each.append(None)
                continue
            title = WRITE_KINDS[key].title(inner["create"], named)
            if inner["create"].get("resourceName"):
                known[inner["create"]["resourceName"]] = title
            each.append(title)
    return named, each


def footer(rows: list, daily, currency: str = "") -> list[str]:
    """The approval list's footer, the same in Paid Media's tool, its form and the buyer's terminal: what goes
    live, and the daily budgets after the batch, in the account's ``currency`` when Google gave it (the design's
    section 7, with the approved label for Paid Media's running total before a daily total is set). Each line
    is buyer text."""
    now = sum(1 for row in rows if isinstance(row, str) and row.endswith(NOW))
    lines = [f"{now} of these changes take effect as soon as you approve, marked 'takes effect now'. Removed items "
             "can't be brought back." if now else
             "Nothing in this batch goes live. Everything is created paused, and you switch campaigns on yourself in "
             "Google Ads."]
    if isinstance(daily, dict) and daily.get("after") is not None:
        if daily.get("total") is None:
            lines.append(f"Paid Media's budgets so far: {_amount(daily['after'], currency)} a day on average.")
        else:
            lines.append(f"Daily budgets in your account after this batch: {_amount(daily['after'], currency)} (your "
                         f"daily total: {_amount(daily['total'], currency)}).")
        lines.append("Google can spend up to twice a daily budget on a busy day, and no more than 30.4 times it in a "
                     "month.")
    return lines


def changes(ops: list[dict], titles: dict | None = None, shown: dict | None = None, now=(),
            funds: dict | None = None, google_names: dict | None = None, currency: str = "") -> list[str]:
    """The approval list: one line per operation, from the operations the KeyRing parsed, and for a
    remove, the title the ledger gave what it made. A campaign's remove names the budget that leaves with
    it (``funds``, the ledger's live {campaign: budget}). A line whose operation's index is in ``now``
    ends with the "takes effect now" mark (effects). Places and languages go by the names Google gave
    them, and amounts in the account's currency. Each line is buyer text."""
    named, _ = _named(ops, titles, shown, google_names, currency)
    rows = []
    for i, op in enumerate(ops):
        for key, inner in op.items():
            if "create" in inner:
                row = WRITE_KINDS[key].row(inner["create"], named)
            elif inner["remove"] in (funds or {}):
                budget = named(funds[inner["remove"]]).removeprefix("the ")
                row = f"Remove {named(inner['remove'])} and its {budget}. Google Ads can't bring them back."
            else:
                row = f"Remove {named(inner['remove'])}. Google Ads can't bring it back."
            rows.append(row + NOW if i in now else row)
    return rows


def titles_of(ops: list[dict], titles: dict | None = None, shown: dict | None = None,
              google_names: dict | None = None) -> list:
    """Each operation's title for the ledger (None for a remove), in the batch's own context."""
    return _named(ops, titles, shown, google_names)[1]


def _refs(ops: list[dict], kinds=("ref",)):
    for i, op in enumerate(ops):
        for key, inner in op.items():
            for name, spec in WRITE_KINDS[key].create.items():
                if "create" in inner and spec.kind in kinds and name in inner["create"]:
                    yield i, key, inner["create"][name], spec.collection


def temporary_problem(ops: list[dict]) -> str | None:
    """A temporary ID that no earlier operation of the batch creates, that two creates share, or whose number another
    create has: Google needs a different negative number for each temporary ID in a batch, whatever it names (Mutate,
    Google Ads API v25)."""
    seen, numbers = set(), {}
    for i, op in enumerate(ops):
        for j, _, ref, _ in _refs([op], ("ref", "anyref")):
            if _NEW_NAME.fullmatch(ref) and ref not in seen:
                return f"operation {i + 1} points at {ref}, which no earlier operation in this batch creates"
        for inner in op.values():
            temporary = inner.get("create", {}).get("resourceName")
            if temporary in seen:
                return f"operation {i + 1} gives {temporary} a second time"
            if temporary:
                number = _NEW_NAME.fullmatch(temporary).group(2)
                if number in numbers:
                    return (f"operation {i + 1} gives {temporary} the number -{number}, which {numbers[number]} has "
                            "already, and Google needs a different number for each temporary ID in a batch")
                seen.add(temporary)
                numbers[number] = temporary
    return None


def link_problem(ops: list[dict]) -> str | None:
    """A link whose field type isn't the kind of the asset this batch creates for it. For an asset the
    ledger made, Google's own validation makes the same check."""
    kinds = {}
    for op in ops:
        create = op.get("assetOperation", {}).get("create")
        if create is not None and create.get("resourceName"):
            kinds[create["resourceName"]] = _asset_type(create)
    for i, op in enumerate(ops):
        create = op.get("campaignAssetOperation", {}).get("create")
        if create is not None and kinds.get(create["asset"], create["fieldType"]) != create["fieldType"]:
            return f"operation {i + 1} links a {kinds[create['asset']]} asset as {create['fieldType']}"
    return None


def made_references(ops: list[dict]) -> list[str]:
    """What the ledger made that this batch's creates point at."""
    return [ref for _, _, ref, _ in _refs(ops) if _MADE_NAME.fullmatch(ref)]


def paused_references(ops: list[dict]) -> list[str]:
    """Campaigns the ledger made that this batch adds to: each must still be PAUSED, read from Google."""
    found = []
    for _, _, ref, collection in _refs(ops):
        if collection == "campaigns" and _MADE_NAME.fullmatch(ref) and ref not in found:
            found.append(ref)
    return found


STATUS_QUERY = "SELECT campaign.resource_name, campaign.status FROM campaign WHERE campaign.resource_name IN ({})"


def status_query(campaigns: list[str]) -> str:
    return STATUS_QUERY.format(", ".join(f"'{name}'" for name in campaigns))


def paused_problem(data, campaigns: list[str]) -> str | None:
    """None when Google says every one of ``campaigns`` is PAUSED."""
    results = data.get("results") if isinstance(data, dict) else None
    if not isinstance(results, list):
        return "their status couldn't be read"
    status = {row.get("resourceName"): row.get("status") for result in results if isinstance(result, dict)
              for row in [result.get("campaign")] if isinstance(row, dict)}
    for name in campaigns:
        if status.get(name) != "PAUSED":
            return f"{name} is {status.get(name, 'not found')}"
    return None


GROUP_STATUS_QUERY = ("SELECT ad_group.resource_name, campaign.status FROM ad_group "
                      "WHERE ad_group.resource_name IN ({})")


def group_references(ops: list[dict]) -> list[str]:
    """Ad groups the ledger made that this batch adds to: each one's campaign must still be PAUSED."""
    found = []
    for _, _, ref, collection in _refs(ops):
        if collection == "adGroups" and _MADE_NAME.fullmatch(ref) and ref not in found:
            found.append(ref)
    return found


def group_status_query(groups: list[str]) -> str:
    return GROUP_STATUS_QUERY.format(", ".join(f"'{name}'" for name in groups))


def group_paused_problem(data, groups: list[str]) -> str | None:
    """None when Google says the campaign of every one of ``groups`` is PAUSED."""
    results = data.get("results") if isinstance(data, dict) else None
    if not isinstance(results, list):
        return "their campaigns' status couldn't be read"
    status = {}
    for result in results:
        if isinstance(result, dict) and isinstance(result.get("adGroup"), dict) and isinstance(result.get("campaign"), dict):
            status[result["adGroup"].get("resourceName")] = result["campaign"].get("status")
    for name in groups:
        if status.get(name) != "PAUSED":
            return f"{name}'s campaign is {status.get(name, 'not found')}"
    return None


# The targeting rail. Every campaign a batch creates comes with its own targeted location and
# language, and no remove leaves a campaign without one of each, counted after the whole batch.
# Counting this batch's creates is sound only while partialFailure is forced to false, so the batch
# goes to Google whole or not at all (write_body); if a batch could partly fail, it wouldn't be.
def _targets(create: dict) -> tuple[int, int]:
    """(targeted locations, languages) a criterion create adds: an exclusion adds neither."""
    return int("location" in create and not create.get("negative")), int("language" in create)


def rail_problem(ops: list[dict]) -> str | None:
    """A campaign this batch creates without its own targeted location and language, credited by its
    temporary ID."""
    counts = {}
    for op in ops:
        create = op.get("campaignOperation", {}).get("create")
        if create is not None:
            if not create.get("resourceName"):
                return f'the campaign "{create["name"]}" needs a temporary ID, so its targeting can name it'
            counts[create["resourceName"]] = [0, 0, create["name"]]
    for op in ops:
        create = op.get("campaignCriterionOperation", {}).get("create")
        if create is not None and create["campaign"] in counts:
            locations, languages = _targets(create)
            counts[create["campaign"]][0] += locations
            counts[create["campaign"]][1] += languages
    for locations, languages, name in counts.values():
        if not locations or not languages:
            return f'the new campaign "{name}" needs at least one targeted location and one language in the same batch'
    return None


def rail_campaigns(ops: list[dict]) -> list[str]:
    """The campaigns whose criteria the batch removes, less the campaigns it removes too: the rail reads
    the rest's live criteria. A campaign the batch removes is exempt, so the undo can run."""
    removed = {op["campaignOperation"]["remove"] for op in ops if "remove" in op.get("campaignOperation", {})}
    found = []
    for op in ops:
        name = op.get("campaignCriterionOperation", {}).get("remove")
        if name is not None:
            campaign = f"customers/{{customer_id}}/campaigns/{_CRITERION.fullmatch(name).group(1)}"
            if campaign not in removed and campaign not in found:
                found.append(campaign)
    return found


RAIL_QUERY = ("SELECT campaign_criterion.resource_name, campaign_criterion.campaign, campaign_criterion.type, "
              "campaign_criterion.negative FROM campaign_criterion WHERE campaign_criterion.campaign IN ({}) "
              "AND campaign_criterion.status != 'REMOVED' AND campaign_criterion.type IN ('LOCATION', 'LANGUAGE')")


def rail_query(campaigns: list[str]) -> str:
    return RAIL_QUERY.format(", ".join(f"'{name}'" for name in campaigns))


def rail_after(ops: list[dict], campaigns: list[str], data, customer_id: str) -> str | None:
    """The rail on removes: each campaign's live criteria (Google's answer to rail_query), less those
    the batch removes, plus those it creates for the campaign. None when every campaign keeps a
    targeted location and a language."""
    results = data.get("results") if isinstance(data, dict) else None
    if not isinstance(results, list):
        return "the campaigns' live targeting couldn't be read from Google"
    fill = lambda name: name.replace("{customer_id}", customer_id)  # noqa: E731
    counts = {fill(name): [0, 0] for name in campaigns}
    removed = {fill(op["campaignCriterionOperation"]["remove"]) for op in ops
               if "remove" in op.get("campaignCriterionOperation", {})}
    for result in results:
        row = result.get("campaignCriterion") if isinstance(result, dict) else None
        if not isinstance(row, dict):
            return "the campaigns' live targeting couldn't be read from Google"
        if row.get("resourceName") in removed or row.get("campaign") not in counts:
            continue
        counts[row["campaign"]][0] += int(row.get("type") == "LOCATION" and not row.get("negative"))
        counts[row["campaign"]][1] += int(row.get("type") == "LANGUAGE")
    for op in ops:
        create = op.get("campaignCriterionOperation", {}).get("create")
        if create is not None and fill(create["campaign"]) in counts:
            locations, languages = _targets(create)
            counts[fill(create["campaign"])][0] += locations
            counts[fill(create["campaign"])][1] += languages
    for name, (locations, languages) in counts.items():
        if not locations or not languages:
            return f"after this batch, {name} would have no targeted location or no language"
    return None


# "Takes effect now" (the design's M6, and Gauge's LOWs at 177ec11f). A row is marked when its change reaches a
# published campaign at once: attaching or detaching the negative list, adding or removing a negative while the
# list is attached, removing the list, and removing an asset's link, a campaign, a targeting criterion, an ad
# group, a keyword, an ad, or a budget a published campaign uses. Published means Google says the campaign is
# ENABLED, read in the ledger's lock. A campaign the batch creates is paused, so it's never read.
NOW = " (takes effect now)"
CAMPAIGN_QUERY = ("SELECT campaign.resource_name, campaign.name, campaign.status FROM campaign "
                  "WHERE campaign.resource_name IN ({})")
ATTACHED_QUERY = ("SELECT campaign_shared_set.shared_set, campaign.resource_name, campaign.status "
                  "FROM campaign_shared_set WHERE campaign_shared_set.shared_set IN ({}) "
                  "AND campaign_shared_set.status != 'REMOVED'")
BUDGET_CAMPAIGNS_QUERY = ("SELECT campaign.resource_name, campaign.campaign_budget, campaign.status FROM campaign "
                          "WHERE campaign.campaign_budget IN ({}) AND campaign.status != 'REMOVED'")


def _campaign_of(name: str) -> str:
    """The campaign an attach's or a campaign asset's resource name starts its ID with."""
    return f"customers/{{customer_id}}/campaigns/{name.rsplit('/', 1)[1].split('~')[0]}"


def _list_of(name: str) -> str:
    """The list a negative's resource name starts its ID with."""
    return f"customers/{{customer_id}}/sharedSets/{name.rsplit('/', 1)[1].split('~')[0]}"


def _group_of(name: str) -> str:
    """The ad group a keyword's or an ad's resource name starts its ID with."""
    return f"customers/{{customer_id}}/adGroups/{name.rsplit('/', 1)[1].split('~')[0]}"


def _marked_group(op: dict) -> str | None:
    """The ad group whose campaign decides whether ``op``'s row is marked: a remove of the ad group
    itself, or of a keyword or an ad in it."""
    (key, inner), = op.items()
    if "remove" not in inner:
        return None
    if key == "adGroupOperation":
        return inner["remove"]
    return _group_of(inner["remove"]) if key in ("adGroupCriterionOperation", "adGroupAdOperation") else None


def _marked_budget(op: dict) -> str | None:
    """The budget whose campaigns decide whether ``op``'s row is marked: a budget's remove."""
    return op.get("campaignBudgetOperation", {}).get("remove")


def _marked(op: dict) -> tuple:
    """(the campaign, the list) whose live state decides whether ``op``'s row is marked; None for either
    that doesn't apply."""
    (key, inner), = op.items()
    if key == "campaignSharedSetOperation":
        return (inner["create"]["campaign"] if "create" in inner else _campaign_of(inner["remove"])), None
    if key == "campaignAssetOperation" and "remove" in inner:
        return _campaign_of(inner["remove"]), None
    if key == "sharedCriterionOperation":
        return None, inner["create"]["sharedSet"] if "create" in inner else _list_of(inner["remove"])
    if key == "sharedSetOperation" and "remove" in inner:
        return None, inner["remove"]
    if key == "campaignOperation" and "remove" in inner:
        return inner["remove"], None
    if key == "campaignCriterionOperation" and "remove" in inner:
        return _campaign_of(inner["remove"]), None
    return None, None


def mark_campaigns(ops: list[dict]) -> list[str]:
    """The campaigns the marks read: each one an attach, a detach or a link's remove names."""
    found = []
    for op in ops:
        campaign, _ = _marked(op)
        if campaign is not None and _MADE_NAME.fullmatch(campaign) and campaign not in found:
            found.append(campaign)
    return found


def mark_lists(ops: list[dict]) -> list[str]:
    """The ledger lists whose attachments the marks read: each one a negative is added to or removed
    from, or that is removed."""
    found = []
    for op in ops:
        _, lst = _marked(op)
        if lst is not None and _MADE_NAME.fullmatch(lst) and lst not in found:
            found.append(lst)
    return found


def mark_groups(ops: list[dict]) -> list[str]:
    """The ledger ad groups whose campaigns the marks read: each one removed, or a keyword or an ad of it."""
    found = []
    for op in ops:
        group = _marked_group(op)
        if group is not None and _MADE_NAME.fullmatch(group) and group not in found:
            found.append(group)
    return found


def mark_budgets(ops: list[dict]) -> list[str]:
    """The ledger budgets whose campaigns the marks read: each one removed."""
    found = []
    for op in ops:
        budget = _marked_budget(op)
        if budget is not None and _MADE_NAME.fullmatch(budget) and budget not in found:
            found.append(budget)
    return found


def budget_campaigns_query(budgets: list[str]) -> str:
    return BUDGET_CAMPAIGNS_QUERY.format(", ".join(f"'{name}'" for name in budgets))


def campaign_query(campaigns: list[str]) -> str:
    return CAMPAIGN_QUERY.format(", ".join(f"'{name}'" for name in campaigns))


def attached_query(lists: list[str]) -> str:
    return ATTACHED_QUERY.format(", ".join(f"'{name}'" for name in lists))


def _results(data) -> list | None:
    results = data.get("results") if isinstance(data, dict) else None
    return results if isinstance(results, list) and all(isinstance(r, dict) for r in results) else None


def effects(ops: list[dict], campaigns_data, lists_data, customer_id: str, groups_data=None, budgets_data=None):
    """(how the approval list shows each campaign read, the indexes of the operations that take effect
    now), from Google's answers to campaign_query, attached_query, group_status_query and
    budget_campaigns_query; or what's wrong, when Google's answer can't say whether a campaign is
    published. A budget that funds no live campaign is never published. A campaign's name is the buyer's own text in
    Google Ads, so a name that breaks the approval list's text rules shows as the campaign's ID alone."""
    own = f"customers/{customer_id}/"

    def mine(name):
        return "customers/{customer_id}/" + name[len(own):] if isinstance(name, str) and name.startswith(own) else None

    campaigns, attached = _results(campaigns_data), _results(lists_data)
    if campaigns is None or attached is None:
        return "Google's answer doesn't say whether the campaigns are published"
    status, shown = {}, {}
    for result in campaigns:
        row = result.get("campaign")
        name = mine(row.get("resourceName")) if isinstance(row, dict) else None
        if name is not None:
            text, cid = row.get("name"), name.rsplit("/", 1)[1]
            status[name] = row.get("status")
            shown[name] = (f'the campaign "{text}" (ID {cid})' if isinstance(text, str) and not _text_problem(text)
                           else f"the campaign with ID {cid}")
    missing = [name for name in mark_campaigns(ops) if name not in status]
    if missing:
        return f"Google's answer doesn't say whether {missing[0]} is published"
    groups = _results(groups_data if groups_data is not None else {"results": []})
    if groups is None:
        return "Google's answer doesn't say whether the ad groups' campaigns are published"
    group_status = {}
    for result in groups:
        group, row = result.get("adGroup"), result.get("campaign")
        name = mine(group.get("resourceName")) if isinstance(group, dict) else None
        if name is not None and isinstance(row, dict):
            group_status[name] = row.get("status")
    missing = [name for name in mark_groups(ops) if name not in group_status]
    if missing:
        return f"Google's answer doesn't say whether {missing[0]}'s campaign is published"
    funding = _results(budgets_data if budgets_data is not None else {"results": []})
    if funding is None:
        return "Google's answer doesn't say which campaigns the budgets fund"
    funded = {}
    for result in funding:
        row = result.get("campaign")
        budget = mine(row.get("campaignBudget")) if isinstance(row, dict) else None
        if budget is not None:
            funded.setdefault(budget, set()).add(row.get("status"))
    live = {}
    for result in attached:
        link, row = result.get("campaignSharedSet"), result.get("campaign")
        if not (isinstance(link, dict) and isinstance(row, dict)):
            return "Google's answer doesn't say where the lists are attached"
        live.setdefault(mine(link.get("sharedSet")), set()).add(row.get("status"))
    for op in ops:  # a list the batch attaches is live where its campaign is, for the batch's own negatives too
        create = op.get("campaignSharedSetOperation", {}).get("create")
        if create is not None:
            live.setdefault(create["sharedSet"], set()).add(status.get(create["campaign"]))
    now = set()
    for i, op in enumerate(ops):
        campaign, lst = _marked(op)
        group, budget = _marked_group(op), _marked_budget(op)
        if (campaign is not None and status.get(campaign) == "ENABLED") or \
                (lst is not None and "ENABLED" in live.get(lst, ())) or \
                (group is not None and group_status.get(group) == "ENABLED") or \
                (budget is not None and "ENABLED" in funded.get(budget, ())):
            now.add(i)
    return shown, now


# The approval list's lookups, read like the marks: the names Google gives the places and languages a batch
# targets (Google Ads API v25's geo_target_constant.canonical_name and language_constant.name), and the
# account's currency (customer.currency_code, which Google calls immutable).
PLACE_QUERY = ("SELECT geo_target_constant.resource_name, geo_target_constant.canonical_name FROM geo_target_constant "
               "WHERE geo_target_constant.resource_name IN ({})")
LANGUAGE_QUERY = ("SELECT language_constant.resource_name, language_constant.name FROM language_constant "
                  "WHERE language_constant.resource_name IN ({})")
CURRENCY_QUERY = "SELECT customer.currency_code FROM customer"
_CURRENCY = re.compile(r"[A-Z]{3}")


def _criteria_constants(ops: list[dict], part: str, field: str) -> list[str]:
    found = []
    for op in ops:
        create = op.get("campaignCriterionOperation", {}).get("create") or {}
        name = (create.get(part) or {}).get(field)
        if name is not None and name not in found:
            found.append(name)
    return found


def places_of(ops: list[dict]) -> list[str]:
    """The places the batch's creates target or exclude, in the batch's order, each once."""
    return _criteria_constants(ops, "location", "geoTargetConstant")


def languages_of(ops: list[dict]) -> list[str]:
    """The languages the batch's creates target, in the batch's order, each once."""
    return _criteria_constants(ops, "language", "languageConstant")


def place_query(places: list[str]) -> str:
    return PLACE_QUERY.format(", ".join(f"'{name}'" for name in places))


def language_query(languages: list[str]) -> str:
    return LANGUAGE_QUERY.format(", ".join(f"'{name}'" for name in languages))


def _rows_of(data, key: str) -> list | None:
    """The rows of a search answer, each one's ``key`` object; None when the answer isn't one. Google leaves
    "results" out when nothing matched."""
    results = data.get("results", []) if isinstance(data, dict) else None
    if not (isinstance(results, list) and all(isinstance(r, dict) and isinstance(r.get(key), dict) for r in results)):
        return None
    return [r[key] for r in results]


def _constant_names(data, key: str, field: str, collection: str) -> dict | None:
    rows = _rows_of(data, key)
    if rows is None:
        return None
    names = {}
    for row in rows:
        name, text = row.get("resourceName"), row.get(field)
        hit = _CONST_NAME.fullmatch(name) if isinstance(name, str) else None
        if hit is None or hit.group(1) != collection or not isinstance(text, str):
            continue
        if key == "geoTargetConstant":  # as Google Ads shows a place: Denver, Colorado, United States
            text = ", ".join(part.strip() for part in text.split(","))
        if not _text_problem(text):
            names[name] = text
    return names


def place_names(data) -> dict | None:
    """{place: its name}, from Google's answer to place_query; None when the answer isn't one. A name is
    Google's own text, so one that breaks the approval list's text rules is left out, and the list shows
    that place's ID alone."""
    return _constant_names(data, "geoTargetConstant", "canonicalName", "geoTargetConstants")


def language_names(data) -> dict | None:
    """{language: its name}, from Google's answer to language_query, as place_names."""
    return _constant_names(data, "languageConstant", "name", "languageConstants")


def currency_of(data) -> str | None:
    """The account's currency code, from Google's answer to CURRENCY_QUERY: "" when the answer gives none as
    three capital letters, so the list's amounts stay plain; None when the answer isn't one."""
    rows = _rows_of(data, "customer")
    if rows is None:
        return None
    codes = [row.get("currencyCode") for row in rows]
    return next((code for code in codes if isinstance(code, str) and _CURRENCY.fullmatch(code)), "")


def _shows_money(fields: dict, values) -> bool:
    return isinstance(values, dict) and any(
        name in values and (spec.kind == "micros" or (spec.kind == "object" and _shows_money(spec.fields or {},
                                                                                               values[name])))
        for name, spec in fields.items())


def shows_money(ops: list[dict]) -> bool:
    """Whether the batch's approval list shows an amount: a create sets a micros field."""
    return any("create" in inner and _shows_money(WRITE_KINDS[key].create, inner["create"])
               for op in ops for key, inner in op.items())


def removes(ops: list[dict]) -> list[str]:
    """The resource names the batch removes."""
    return [inner["remove"] for op in ops for inner in op.values() if "remove" in inner]


def campaign_budgets(ops: list[dict], names: list[str]) -> dict:
    """{campaign: budget} for each campaign this batch made, each by its made name: the budget this batch made
    for it, or one the ledger made earlier."""
    made = {inner["create"]["resourceName"]: name for op, name in zip(ops, names) for inner in op.values()
            if "create" in inner and inner["create"].get("resourceName")}
    return {name: made.get(inner["create"]["campaignBudget"], inner["create"]["campaignBudget"])
            for op, name in zip(ops, names) for key, inner in op.items()
            if key == "campaignOperation" and "create" in inner}


def leaving_budgets(ops: list[dict], funds: dict) -> list[str]:
    """The budgets that leave with a campaign this batch removes, from ``funds``, the ledger's live {campaign:
    budget}. A budget that isn't shared keeps its status in sync with its campaign's (CampaignBudget's
    explicitly_shared, Google Ads API v26), so the campaign's remove removes it."""
    return [funds[name] for name in removes(ops) if name in funds]


def budget_problem(ops: list[dict], titles: dict | None, funds: dict) -> tuple | None:
    """(the ledger's reason, what's wrong) when the batch would have one of Paid Media's budgets fund a second
    campaign, which Google refuses for a budget that isn't shared, or would remove a budget beside the campaign
    it leaves with; None otherwise. ``funds`` is the ledger's live {campaign: budget}."""
    named, _ = _named(ops, titles)
    funded = {budget: campaign for campaign, budget in funds.items()}
    for op in ops:
        for key, inner in op.items():
            if key == "campaignOperation" and "create" in inner:
                budget = inner["create"]["campaignBudget"]
                if budget in funded:
                    return ("one_budget_one_campaign", f"{named(budget)} already funds {named(funded[budget])}, "
                                                       "and each of Paid Media's budgets funds one campaign")
                funded[budget] = inner["create"].get("resourceName")
    gone = set(removes(ops))
    for campaign, budget in funds.items():
        if campaign in gone and budget in gone:
            return ("budget_leaves_with_campaign", f"{named(budget)} leaves with {named(campaign)}, which this "
                                                   "batch removes, so remove the campaign alone")
    return None


def remove_operation(name: str) -> dict | None:
    """The operation that removes ``name``, one Paid Media made; None for what Google Ads keeps, an asset."""
    match = _MADE_NAME.fullmatch(name) if isinstance(name, str) else None
    for key, kind in WRITE_KINDS.items():
        if match and match.group(1) == kind.collection and kind.removable:
            return {key: {"remove": name}}
    return None


def write_results(ops: list[dict], response, customer_id: str) -> list[str]:
    """Each operation's resource name, with {customer_id} in place of the ID, from Google's answer to
    the batch. Raises WriteRefused when the answer isn't one result per operation, in this account."""
    answers = response.get("mutateOperationResponses") if isinstance(response, dict) else None
    if not (isinstance(answers, list) and len(answers) == len(ops)):
        raise WriteRefused("read_back", "Google's answer doesn't give one result per operation.")
    names = []
    for op, answer in zip(ops, answers):
        (key, inner), = op.items()
        kind = WRITE_KINDS[key]
        result = answer.get(kind.result) if isinstance(answer, dict) else None
        name = result.get("resourceName") if isinstance(result, dict) else None
        match = _DONE_NAME.fullmatch(name) if isinstance(name, str) else None
        made = f"customers/{{customer_id}}/{match.group(2)}/{match.group(3)}" if match else None
        if match is None or match.group(1) != customer_id or match.group(2) != kind.collection \
                or ("remove" in inner and made != inner["remove"]):
            raise WriteRefused("read_back", "Google's answer names something this batch didn't ask for.")
        names.append(made)
    return names


def _camel(snake: str) -> str:
    first, *rest = snake.split("_")
    return first + "".join(part.title() for part in rest)


def read_back(ops: list[dict], names: list[str], customer_id: str, read, leaving=()) -> str:
    """"ok" when Google holds what the batch approved, "mismatch" when it doesn't, and "failed" when it
    can't be read. ``read`` sends one query through the KeyRing's own search, and returns Google's data
    or None. Each budget in ``leaving`` left with its campaign, so it must read back removed too."""
    by_kind: dict[str, list] = {}
    for op, name in zip(ops, names):
        (key, inner), = op.items()
        by_kind.setdefault(key, []).append((inner, name.replace("{customer_id}", customer_id)))
    for key, items in by_kind.items():
        kind = WRITE_KINDS[key]
        listed = ", ".join(f"'{name}'" for _, name in items)
        data = read(f"SELECT {', '.join(f'{kind.gaql}.{field}' for field in kind.reads)} FROM {kind.gaql} "
                    f"WHERE {kind.gaql}.resource_name IN ({listed})")
        if not isinstance(data, dict):
            return "failed"
        rows = {}
        for result in data.get("results", []):
            row = result.get(_camel(kind.gaql)) if isinstance(result, dict) else None
            if isinstance(row, dict):
                rows[row.get("resourceName")] = row
        for inner, name in items:
            row = rows.get(name)
            if "remove" in inner:
                if row is not None and row.get("status") != "REMOVED":
                    return "mismatch"
            elif row is None or kind.check(inner["create"], row):
                return "mismatch"
    if leaving:
        filled = [name.replace("{customer_id}", customer_id) for name in leaving]
        listed = ", ".join(f"'{name}'" for name in filled)
        data = read(f"SELECT campaign_budget.resource_name, campaign_budget.status FROM campaign_budget "
                    f"WHERE campaign_budget.resource_name IN ({listed})")
        if not isinstance(data, dict):
            return "failed"
        for result in data.get("results", []):
            row = result.get("campaignBudget") if isinstance(result, dict) else None
            if isinstance(row, dict) and row.get("resourceName") in filled and row.get("status") != "REMOVED":
                return "mismatch"
    return "ok"


# The account's live daily budgets: every budget that isn't REMOVED, a paused campaign's included.
LIVE_DAILY_QUERY = ("SELECT campaign_budget.resource_name, campaign_budget.amount_micros, "
                    "campaign_budget.total_amount_micros, campaign_budget.status FROM campaign_budget "
                    "WHERE campaign_budget.status != 'REMOVED'")
LIVE_DAILY_PAGES = 50


def micros(value) -> str | None:
    """A whole number of micros above 0, as a string; None for anything else."""
    return _micros(value)


def money(micros_value) -> str:
    """Micros as an amount, as the approval list shows one."""
    return _money(str(micros_value))


def live_daily_rows(data) -> int | None:
    """One page of LIVE_DAILY_QUERY's answer, summed; None when it isn't one. A budget with a total
    over a period, instead of a daily amount, counts its whole total."""
    results = data.get("results", []) if isinstance(data, dict) else None
    if not isinstance(results, list):
        return None
    total = 0
    for result in results:
        row = result.get("campaignBudget") if isinstance(result, dict) else None
        if not isinstance(row, dict):
            return None
        if row.get("status") == "REMOVED":
            continue
        amount = row.get("amountMicros", row.get("totalAmountMicros"))
        if isinstance(amount, int) and not isinstance(amount, bool):
            amount = str(amount)
        if not (isinstance(amount, str) and amount.isascii() and amount.isdigit()):
            return None
        total += int(amount)
    return total


def live_daily_budgets(data) -> list | None:
    """One page of LIVE_DAILY_QUERY's answer, as (resource name, daily micros) for each live budget; None when it
    isn't one. A budget with a total over a period counts its whole total, as in live_daily_rows."""
    results = data.get("results", []) if isinstance(data, dict) else None
    if not isinstance(results, list):
        return None
    budgets = []
    for result in results:
        row = result.get("campaignBudget") if isinstance(result, dict) else None
        if not isinstance(row, dict):
            return None
        if row.get("status") == "REMOVED":
            continue
        amount = row.get("amountMicros", row.get("totalAmountMicros"))
        if isinstance(amount, int) and not isinstance(amount, bool):
            amount = str(amount)
        if not (isinstance(amount, str) and amount.isascii() and amount.isdigit()) \
                or not isinstance(row.get("resourceName"), str):
            return None
        budgets.append((row["resourceName"], int(amount)))
    return budgets


def batch_daily(ops: list[dict]) -> int:
    """The daily micros this batch's new budgets add."""
    return sum(int(inner["create"]["amountMicros"]) for op in ops for key, inner in op.items()
               if key == "campaignBudgetOperation" and "create" in inner)


def budget_amounts(ops: list[dict], names: list[str]) -> dict:
    """{resource name: daily micros} for the budgets this batch made."""
    return {name: inner["create"]["amountMicros"] for op, name in zip(ops, names)
            for key, inner in op.items() if key == "campaignBudgetOperation" and "create" in inner}
