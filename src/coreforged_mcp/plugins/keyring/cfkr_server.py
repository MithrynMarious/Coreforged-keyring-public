"""KeyRing — sovereign secrets for AI agents.

Your API keys never appear in tool results, conversation context, or logs.
The keyring retrieves the secret, makes the authenticated API call, and returns
only the response data.

Works standalone:  python cfkr_server.py
Works docked:     coreforged-mcp run  (auto-discovered via plugin.json)
"""

import base64
import hashlib
import datetime
import json
import os
import re
import sys
import logging
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, timedelta

from mcp.server.fastmcp import Context, FastMCP

_KEYRING_DIR = os.path.dirname(os.path.abspath(__file__))
if _KEYRING_DIR not in sys.path:
    sys.path.insert(0, _KEYRING_DIR)

from cfkr_crypto import (decrypt_store, migrate_to_encrypted, write_secrets, StoreDecryptError, StoreVersionError,
                         StoreWriteRefused)
from cfkr_agent_identity import resolve_caller
from cfkr_notes import read_section, append_to_section, note_refusal, read_all as read_all_notes
from cfkr_safe_http import safe_urlopen, redirect_location
from cfkr_keyring_paths import (resolve_path as _resolve_shared, user_keyring_dir, principal_for as _alias_principal,
                                store_words as _store_words)
import cfkr_old_names
import cfkr_held_names as held_names
import cfkr_remove
import cfkr_cli_bridge as cli_bridge
import cli_adapters
import cfkr_control_signing as control_signing
import cfkr_declarations as declarations
import cfkr_oauth_loopback as oauth_loopback
import cfkr_ads_ledger as ads_ledger
import cfkr_crypto

try:
    from coreforged_mcp import cfmcp_principal  # the variable the gateway's wrapper sets, by the name it uses too
except ImportError:  # run without the gateway's package, or beside one that predates it
    cfmcp_principal = None
try:
    from coreforged_mcp import cfmcp_meter  # the license meter, for a product docked beside this KeyRing
except ImportError:  # as above; then no docked product's case can start here
    cfmcp_meter = None
try:
    from coreforged_mcp.cfmcp_errors import flag_failures, tool_error  # one shape for every failure
except ImportError:  # as above; then a failure keeps its old shape, the sentence alone
    def tool_error(category, message, *, retryable=None, tried=None, partial=None, **detail):
        return {"error": message, **detail}

    def flag_failures(fn, tool_name=None):
        return fn

logging.basicConfig(level=logging.INFO, format="%(name)s %(levelname)s %(message)s")
log = logging.getLogger("keyring")

# The category each refusal reason goes out under (cfmcp_errors' five), which tells an agent what to do next.
_REASON_CATEGORY = {
    "admin_caller": "permission", "caller_not_allowed": "permission", "identity_claim_conflict": "permission",
    "no_principal": "permission", "not_granted_by_name": "permission", "permission_denied": "permission",
    "unverified_admin": "permission",
    "approval_account": "permission", "needs_approval": "permission", "write_scope": "permission",
    "ads_route": "validation", "anthropic_route": "validation", "write_reference": "validation",
    "bad_body": "validation", "bad_command": "validation", "bad_customer_id": "validation",
    "bad_endpoint": "validation", "bad_name": "validation", "bad_params": "validation", "bad_service": "validation",
    "bad_timeout": "validation", "bad_url": "validation", "bad_working_dir": "validation",
    "caller_destination": "validation", "dam_route": "validation", "insecure_scheme": "validation",
    "no_adapter": "validation", "no_base_url": "validation", "secret_not_found": "validation",
    "wrong_secret": "validation",
    "command_refused": "business", "declared_secret": "business", "host_binding": "business",
    "launch_refused": "business", "licence_meter": "business", "license_record": "business",
    "no_binding": "business", "not_custom": "business", "private_key_material": "business",
    "lookup_later": "transient", "remove_refused": "internal", "signing_key": "business", "ssrf": "business", "unusable_secret": "business",
    "wildcard_custom": "business",
    "store_unreadable": "internal",
}

_NO_BODY = "The service answered HTTP {status}, with no readable body."
_TRIED_FRESH_TOKEN = "Google refused the token, so a fresh one was minted and the request sent once more."
_TRIED_AGAIN = "The first try failed for a moment, so the request was sent once more."


def _refusal(reason: str, message: str, **detail) -> dict:
    """A refusal's body, under its reason's category (permission for a reason the table doesn't name)."""
    return tool_error(_REASON_CATEGORY.get(reason, "permission"), message, **detail)


def _status_category(status) -> str:
    """The category of a service's HTTP error answer, by its status."""
    if status in (401, 403):
        return "permission"
    if status == 409:
        return "business"
    if status == 429 or (isinstance(status, int) and status >= 500):
        return "transient"
    return "validation"


def _safe_to_resend(method) -> bool:
    """Whether a request that may already have reached the service can be sent again as it is."""
    return str(method or "GET").upper() in ("GET", "HEAD", "OPTIONS")


def _http_failed(status, text: str, method) -> dict:
    """The body for a service's HTTP error answer: its category by the status, and for a transient one a retry
    only when the request is safe to send again, since the service had it."""
    category = _status_category(status)
    return tool_error(category, text or _NO_BODY.format(status=status), status=status,
                      retryable=_safe_to_resend(method) if category == "transient" else None)


def _request_failed(e: BaseException, retryable: bool = False, **detail) -> dict:
    """The body for a request that raised. It names the exception's type only, never its text, which can quote
    the request. A timeout or a lost connection is transient; anything else is internal."""
    transient = isinstance(e, (TimeoutError, ConnectionError, urllib.error.URLError))
    return tool_error("transient" if transient else "internal", f"Request failed ({type(e).__name__}).",
                      retryable=retryable if transient else None, **detail)

_USER_KEYRING_DIR = user_keyring_dir()


def _resolve_path(filename):
    """Check user keyring dir first, fall back to plugin dir. Shared with
    cfkr_hostbind_cli through cfkr_keyring_paths, so the CLI edits the manifest this server
    reads."""
    return _resolve_shared(filename, _KEYRING_DIR)


SECRETS_PATH = os.environ.get(
    "KEYRING_SECRET_STORE",
    _resolve_path(".secrets.json"),
)
MANIFEST_PATH = _resolve_path("secret_manifest.json")
PERMISSIONS_PATH = _resolve_path("permissions.json")
LEDGER_PATH = os.path.join(_USER_KEYRING_DIR, "checkout_ledger.jsonl")

# --- the three file paths, read on every call -----------------------------------------------------------------------
# A fresh install has no copy of the manifest, the grants or the store in the user keyring folder until the first
# `keyring add` writes one, so paths resolved once, at start, sit on the package's empty templates and never see that
# first key until the gateway restarts. Each name below is resolved again when it is read, and moves to the user
# folder's copy as soon as that copy exists, so the first key is listed and served with no restart. A path that
# something else has set (a test, or code that repoints the module) is left as it is: only a value this module put
# there is replaced.
_OWN_PATHS = {"SECRETS_PATH": SECRETS_PATH, "MANIFEST_PATH": MANIFEST_PATH, "PERMISSIONS_PATH": PERMISSIONS_PATH}
_PATH_FILES = {"MANIFEST_PATH": "secret_manifest.json", "PERMISSIONS_PATH": "permissions.json"}


def _current_path(name: str) -> str:
    held = globals()[name]
    if held != _OWN_PATHS.get(name):
        return held
    if name == "SECRETS_PATH":
        fresh = os.environ.get("KEYRING_SECRET_STORE", _resolve_path(".secrets.json"))
    else:
        fresh = _resolve_path(_PATH_FILES[name])
    if fresh != held:
        globals()[name] = _OWN_PATHS[name] = fresh
    return fresh


def _manifest_path() -> str:
    return _current_path("MANIFEST_PATH")


def _permissions_path() -> str:
    return _current_path("PERMISSIONS_PATH")


def _secrets_path() -> str:
    return _current_path("SECRETS_PATH")
# --- end of the live paths --------------------------------------------------------------------------------------------

mcp = FastMCP(
    "keyring",
    instructions=(
        "KeyRing — sovereign secrets for AI agents. "
        "API keys never appear in tool results. "
        "Use keyring_list_available to see accessible secrets, "
        "keyring_authenticated_request to make API calls with managed credentials, "
        "and keyring_run_cli to run a CLI tool with a managed credential in its environment."
    ),
)


def keep_old_names() -> tuple[str, ...]:
    """DAM 0.1.0 to 0.1.4 read the store with `from crypto import ...`, the name cfkr_crypto had before the
    cfkr_ prefix. The gateway calls this just before it docks such a copy, and at no other time, so that name
    is cfkr_crypto's second one only while a copy that uses it is in the loadout being docked (cfkr_old_names).
    Loading this module registers nothing. Returns the old names it could not keep because another module
    already holds them: that copy gets that module and reads its keys as missing."""
    cfkr_old_names.register_bare_names()
    return cfkr_old_names.taken_bare_names()


def _control_identity(path: str) -> str | None:
    """The signed-control identity of ``path`` when it is one of the signed control files, else None.
    The paths are read from the module globals on each call, so a test that repoints one is matched."""
    for identity, const in (("permissions.json", _permissions_path()), ("secret_manifest.json", _manifest_path())):
        if path == const:
            return identity
    return None


def _load_json(path: str) -> dict:
    identity = _control_identity(path)
    if identity is not None:
        control_signing.verify(path, identity)  # refuse a tampered or unsigned control file
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _load_secrets() -> dict:
    """Load secrets, handling both encrypted and plaintext formats.

    A store that exists but can't be read raises StoreDecryptError rather than
    returning {} -- silently treating a broken store as "no secrets" would
    make every lookup report "secret not found" instead of the real problem.
    Both read paths are covered: decrypt_store()
    already raises its own typed StoreDecryptError, but migrate_to_encrypted()
    runs first and has its own unguarded json.loads() on a plaintext-shaped
    store, which otherwise raises a raw json.JSONDecodeError straight past
    this function. Re-raising with the store's path here means a tool-level
    catch (e.g. keyring_run_cli's `except Exception` -> refuse()) surfaces
    something a buyer can act on, never a raw cryptography/json traceback.
    """
    if not os.path.exists(_secrets_path()):
        return {}
    try:
        migrate_to_encrypted(_secrets_path())
        with open(_secrets_path(), encoding="utf-8") as f:
            raw = f.read()
        return decrypt_store(raw)
    except StoreVersionError as e:
        # A newer KeyRing wrote it: the remedy is the update, never the master key.
        raise StoreVersionError(f"the KeyRing store at '{_secrets_path()}' could not be read: {e}") from None
    except StoreWriteRefused as e:
        # migrate_to_encrypted couldn't take the store's lock: another KeyRing process is writing it. The
        # master key isn't the problem, so nobody is sent to it.
        raise StoreDecryptError(f"the KeyRing store at '{_secrets_path()}' could not be read just now: {e}") from None
    except Exception as e:
        raise StoreDecryptError(
            f"the KeyRing store at '{_secrets_path()}' could not be read "
            f"({type(e).__name__}: {e}); its master key could not be loaded"
        ) from None


def _store_unreadable(e: Exception) -> str:
    """What a tool says when the store can't be read. A store a newer KeyRing wrote needs the
    gateway updated and is never reported as a lost key; anything else names only the
    exception's type, never its text."""
    if isinstance(e, StoreVersionError):
        return ("The KeyRing store was written by a newer KeyRing. Update the gateway "
                "(pipx upgrade coreforged-mcp), then try again.")
    return f"The KeyRing store could not be read ({type(e).__name__})."


def _get_secret(name: str) -> str | None:
    """Read a secret value. It is used only for API calls and never returned."""
    secrets = _load_secrets()
    return secrets.get(name)


# The KeyRing's own names for no caller in particular: the caller a launch that names none runs as, and the entry an
# unlisted caller falls back to. Their grants never reach a product's key.
_DEFAULTS = ("default", "_default")


def _granted(caller_id: str | None, perms: dict) -> tuple:
    """(what the grants in ``perms`` let ``caller_id`` use, whether those are default's or _default's): its own entry,
    or _default's for a caller with none. No principal (None) gets nothing, and a product's principal its own entry
    alone, and only while its product is docked."""
    if caller_id is None:
        return [], False
    if _is_product(caller_id):
        own = perms.get(caller_id) if cfmcp_principal.is_docked(caller_id) else None
        return (own if isinstance(own, list) else []), False
    if caller_id in perms:
        return perms[caller_id], isinstance(caller_id, str) and caller_id.lower() in _DEFAULTS
    return perms.get("_default", []), True


def _owners(secret_name, perms: dict) -> list[str]:
    """The principals of the products whose key ``secret_name`` is, in a gateway that manages principals: the product
    whose route the KeyRing declares it for, first (cfkr_declarations.route_principal), then each product whose own
    entry in ``perms``, under its principal in any case, grants it by that exact name. None for a key kept for no
    product."""
    products = GATEWAY_PRINCIPALS | cfmcp_principal.docked()
    owners = [declarations.route_principal(secret_name)]
    owners += [holder.lower() for holder, names in perms.items()
               if isinstance(holder, str) and holder.lower() in products and isinstance(names, list)
               and secret_name in names]
    return list(dict.fromkeys(owner for owner in owners if owner is not None))


def _may_use(caller_id: str | None, secret_name, perms: dict) -> bool:
    """Whether the grants in ``perms`` let ``caller_id`` use ``secret_name``: a "*", or that name. In a gateway that
    manages principals a product's key (_owners) is kept from every other caller: a "*" reaches only the holder's own,
    a grant of the key by its exact name keeps it, and default's and _default's grants never reach it at all. The
    Anthropic API key is kept tighter, in a gateway or not: only the principal of the KeyRing's Anthropic proxy may use
    it, by a grant of its own, and no other caller's grant reaches it, a "*" or the key's own name."""
    allowed, defaults = _granted(caller_id, perms)
    if not ("*" in allowed or secret_name in allowed):
        return False
    if declarations.is_anthropic_name(secret_name):
        return caller_id == declarations.route_principal(secret_name) and not defaults
    if not _managed():
        return True
    owners = _owners(secret_name, perms)
    if not owners or caller_id in owners:
        return True
    return not defaults and secret_name in allowed


def _check_permission(caller_id: str | None, secret_name: str) -> bool:
    return _may_use(caller_id, secret_name, _load_json(_permissions_path()))


def _granted_by_name(caller_id: str | None, secret_name: str) -> bool:
    """Is ``secret_name`` listed, as that exact name, in the caller's own entry in the grants? A "*"
    grant doesn't count, and neither does _default, the entry an unlisted caller falls back to: using
    a secret and destroying one are different powers, and removal can't be undone. Only
    keyring_remove_secret asks. No principal, and a product's whose product isn't docked, has no grant, and default's
    and _default's own entries never grant a product's key."""
    if caller_id is None or (_is_product(caller_id) and not cfmcp_principal.is_docked(caller_id)):
        return False
    perms = _load_json(_permissions_path())
    own = perms.get(caller_id)
    if not (isinstance(own, list) and secret_name in own):
        return False
    return not (_managed() and isinstance(caller_id, str) and caller_id.lower() in _DEFAULTS
                and _owners(secret_name, perms))


def _resolve_caller_identity(
    agent_id: str | None = None,
    did: str | None = None,
    agentmail_inbox: str | None = None,
):
    """Resolve and verify caller identity."""
    secrets = _load_secrets()
    return resolve_caller(
        agent_id=agent_id,
        did=did,
        agentmail_inbox=agentmail_inbox,
        keyring_secrets=secrets,
    )


def _ledger_line(entry: dict) -> str:
    import datetime
    import coreforged_mcp
    line = {"ts": datetime.datetime.now(datetime.timezone.utc).isoformat(), "route": coreforged_mcp._route, **entry}
    return json.dumps(line) + "\n"


def _append_ledger(entry: dict) -> bool:
    """Append one line to the checkout ledger, creating its directory. True if written."""
    try:
        os.makedirs(os.path.dirname(os.path.abspath(LEDGER_PATH)), exist_ok=True)
        with open(LEDGER_PATH, "a", encoding="utf-8") as f:
            f.write(_ledger_line(entry))
        return True
    except OSError:
        log.warning("Failed to write checkout ledger")
        return False


def _open_ledger():
    """The checkout ledger, opened to append one line; None if it can't be opened. The
    google-ads route opens it before it sends anything and writes its line after."""
    try:
        os.makedirs(os.path.dirname(os.path.abspath(LEDGER_PATH)), exist_ok=True)
        return open(LEDGER_PATH, "a", encoding="utf-8")
    except OSError:
        log.warning("Failed to open checkout ledger")
        return None


def _call_fields() -> dict:
    """What a checkout or denial line adds in a gateway that manages principals: the tool whose call it is, and where
    the call's principal came from, its wrapper, the launch (``loadout``), or none, as when the launch names a product's
    principal. Nothing on the KeyRing's own."""
    if not _managed():
        return {}
    current = cfmcp_principal.principal.get()
    if isinstance(current, str):
        source = "wrapper"
    elif current is cfmcp_principal.LAUNCH_CALLER and _served_launch_caller() is not None:
        source = "loadout"
    else:
        source = "none"
    return {"tool": cfmcp_principal.tool.get(), "principal_from": source}


def _log_checkout(agent_id: str, secret_name: str, service: str, purpose: str | None, **extra) -> bool:
    return _append_ledger({"agent": agent_id, "secret": secret_name, "service": service,
                           "purpose": purpose, **_call_fields(), **extra})


def _log_denial(agent_id: str | None, secret_name: str, service: str, reason: str, **extra) -> bool:
    return _append_ledger({"status": "denied", "agent": agent_id, "secret": secret_name,
                           "service": service, "reason": reason, **_call_fields(), **extra})


def record_docking(plugin: str, principal: str, docked: bool, by: str | None = None, consent: str | None = None,
                   refused: str | None = None, why: str | None = None) -> bool:
    """One line for a product's principal as its product docks (the KeyRing serves it from then on) or undocks (it no
    longer does), and for one while the gateway runs, who asked: "claim", "menu" or "agent", and for a dock, the yes it
    docked on (consent, which the gateway decides: "claim", "menu", "standing" or "tty"; a line an earlier version wrote
    may say "elicited"). An agent's dock the gateway refused for want of the user's yes has a line too: its status is
    the code (``refused``, needs_your_yes), with ``why``, and no consent. Not a tool: the gateway that docked this
    KeyRing calls it, with names from its product table and its own words for the rest. True if it was written."""
    status = refused or ("docked" if docked else "undocked")
    said = {key: value for key, value in (("by", by), ("consent", consent), ("why", why)) if value}
    return _append_ledger({"status": status, "agent": principal, "plugin": plugin, **said})


def record_standing_yes(plugin: str, principal: str, on: bool, by: str) -> bool:
    """One line for a product's standing yes, the user's leave for the agent to dock it with no question, as it is
    turned on or off, and how (STANDING_BY: "terminal" or "terminal-once" for a yes typed at a terminal,
    "menu" for the switch, "elicitation" for an earlier version's dialog). Not a tool: the gateway that docked this
    KeyRing calls it, with names from its product table. A standing yes with no line behind it was set past the gateway.
    True if it was written."""
    return _append_ledger({"status": "standing_yes_on" if on else "standing_yes_off", "agent": principal,
                           "plugin": plugin, "by": by})


# --- Bind a secret to its host and its caller. ---

# The fixed API host per known service. A known service always uses its own host;
# a caller's base_url is dropped, never honoured.
KNOWN_BASES = {
    "github": "https://api.github.com",
    "stripe": "https://api.stripe.com/v1",
    "openai": "https://api.openai.com/v1",
    "anthropic": "https://api.anthropic.com/v1",
    "ga4": "https://analyticsdata.googleapis.com/v1beta",
    "search-console": "https://searchconsole.googleapis.com/v1",
    "pagespeed": "https://pagespeedonline.googleapis.com/pagespeedonline/v5",
    "agentmail": "https://api.agentmail.to",
    "polar": "https://api.polar.sh/v1",
    "linear": "https://api.linear.app",
}

# The generic path never mints a token (its GA4 entry sends the secret as a plain Bearer
# token, so a service-account JSON must never travel it). The routes that do mint, google-ads
# and the DAM route, are dispatched before the generic path and keep the
# key themselves. Private-key material is therefore refused on the generic path: the exemption
# is keyed on a dispatched minting adapter, and the generic path has none.
def _service_mints_tokens(service: str) -> bool:
    return False

_CALLER_ALIASES_PATH = _resolve_path("caller_aliases.json")
_PEM_PRIVATE_KEY = re.compile(
    r"-----\s*BEGIN\s+(?:[A-Za-z0-9]+\s+)*PRIVATE\s+KEY(?:\s+BLOCK)?\s*-----", re.IGNORECASE)
_METADATA_HOSTS = {"metadata.google.internal", "169.254.169.254"}


def _host_matches(hostname: str, allowed: str) -> bool:
    """Exact match, or a single leading ``*.`` wildcard over one-or-more labels.
    Not a suffix match: 'example.com' never authorises 'sub.example.com'."""
    hostname = (hostname or "").lower().rstrip(".")
    allowed = (allowed or "").lower().rstrip(".")
    if not hostname or not allowed:
        return False
    if allowed.startswith("*."):
        suffix = allowed[2:]
        return bool(suffix) and hostname.endswith("." + suffix)
    return hostname == allowed


class _LookupLater(Exception):
    """A host's name lookup failed for now (EAI_AGAIN) and may work in a moment. Nothing is sent: it fails closed."""


# What a send says when its host's lookup failed for now.
_LOOKUP_LATER = "'{host}' couldn't be looked up just now, so nothing was sent. Try again in a moment."


def _resolve_ips(host: str) -> list[str]:
    """Every address a host resolves to; a literal IP resolves to itself.
    Isolated so a test can stub it. Unresolvable → empty (treated as blocked)."""
    import ipaddress
    import socket
    try:
        ipaddress.ip_address(host)
        return [host]
    except ValueError:
        pass
    try:
        return [info[4][0] for info in socket.getaddrinfo(host, None)]
    except socket.gaierror as e:
        if e.errno == getattr(socket, "EAI_AGAIN", None):  # a lookup that may work in a moment
            raise _LookupLater() from None
        return []
    except (UnicodeError, ValueError):
        # A label over 63 chars raises UnicodeError from the idna codec; fail
        # closed rather than let it escape as a 500.
        return []


def _ssrf_error(host: str) -> str | None:
    """A reason if the host is private/loopback/link-local/reserved/metadata or
    does not resolve; None if every resolved address is public."""
    import ipaddress
    if host in _METADATA_HOSTS:
        return f"'{host}' is a metadata address and is blocked (SSRF)."
    ips = _resolve_ips(host)
    if not ips:
        return f"'{host}' does not resolve to a public address."
    for ip in ips:
        try:
            addr = ipaddress.ip_address(ip)
        except ValueError:
            return f"'{host}' resolves to an unparseable address."
        # Unwrap an IPv4-mapped IPv6 address (::ffff:127.0.0.1) so the embedded
        # v4 is judged, not the wrapper.
        mapped = getattr(addr, "ipv4_mapped", None)
        if mapped is not None:
            addr = mapped
        # `not is_global` also blocks CGNAT/Tailscale (100.64/10, e.g. Alibaba's
        # 100.100.100.200) and benchmarking/documentation ranges.
        if (not addr.is_global or addr.is_private or addr.is_loopback or addr.is_link_local
                or addr.is_reserved or addr.is_multicast or addr.is_unspecified):
            return f"'{host}' resolves to a private or reserved address and is blocked (SSRF)."
    return None


def _json_carries_private_key(obj) -> bool:
    """Walk decoded JSON for a private_key field (any case, - or _), a nested one,
    a JWK private component (kty + d), or a string value that is a PEM block."""
    if isinstance(obj, dict):
        for k, v in obj.items():
            if isinstance(k, str) and k.strip().lower().replace("-", "_") == "private_key" and v:
                return True
            if _json_carries_private_key(v):
                return True
        if isinstance(obj.get("kty"), str) and obj.get("d"):
            return True
        return False
    if isinstance(obj, list):
        return any(_json_carries_private_key(x) for x in obj)
    return isinstance(obj, str) and bool(_PEM_PRIVATE_KEY.search(obj))


def _is_private_key_material(secret: str | None) -> bool:
    """Any PEM private-key block (any case/whitespace, PGP included), or JSON
    (BOM-stripped, escape-decoded, walked recursively) with a private_key field or
    a JWK private 'd'."""
    if not isinstance(secret, str):
        return False
    text = secret.lstrip("\ufeff")
    if _PEM_PRIVATE_KEY.search(text):
        return True
    stripped = text.strip()
    if stripped[:1] in ("{", "["):
        try:
            data = json.loads(stripped)
        except (json.JSONDecodeError, ValueError):
            return False
        return _json_carries_private_key(data)
    return False


_SERVICE_NAME_RE = re.compile(r"^[a-z0-9_-]+$")


def _valid_service_name(service: str) -> bool:
    return isinstance(service, str) and bool(_SERVICE_NAME_RE.match(service))


def _has_forbidden_chars(text) -> bool:
    """Whitespace/control chars in an endpoint would carry a URL-embedded secret
    into an InvalidURL error."""
    return isinstance(text, str) and any(c.isspace() or ord(c) < 0x20 or ord(c) == 0x7f for c in text)


def _manifest_entry(secret_name: str) -> dict:
    secrets = _load_json(_manifest_path()).get("secrets", {})
    base = secret_name.split(":", 1)[0]
    if isinstance(secrets, dict):
        entry = secrets.get(base)
        return entry if isinstance(entry, dict) else {}
    if isinstance(secrets, list):
        for e in secrets:
            if isinstance(e, dict) and e.get("name") == base:
                return e
    return {}


def _host_binding(secret_name: str) -> list[str] | None:
    hosts = _manifest_entry(secret_name).get("hosts")
    if isinstance(hosts, list) and all(isinstance(h, str) for h in hosts):
        return hosts
    return None


def _service_is_custom(secret_name: str) -> bool:
    return bool(_manifest_entry(secret_name).get("custom"))


def principal_for(name: str | None) -> str:
    """The permissions principal a launch name (or a claimed inbox/DID) maps to: its entry in the
    alias map, matched in any case, or the name itself when the map has none.

    Plugins may call it. It isn't a tool: only code docked in this gateway calls it. A grant made
    with `keyring add --grant <name>` lands on this principal, and a gateway launched as <name>
    serves it, so a product plugin compares it with keyring_list_available's "agent" to tell
    whether the gateway runs as the caller its names are granted to. It reads the alias map only,
    never the store, the grants or a value.

    In a gateway that manages principals, an entry naming a product's principal on either side is
    ignored, so a product's principal is never another name's, and no other name maps to it."""
    control_signing.verify(_CALLER_ALIASES_PATH, "caller_aliases.json")  # refuse a tampered caller map
    control_signing.require_present(_CALLER_ALIASES_PATH, "caller_aliases.json")  # and one signed that has gone
    mapped = _alias_principal(name, _CALLER_ALIASES_PATH)
    if GATEWAY_PRINCIPALS is not None and any(isinstance(n, str) and n.lower() in GATEWAY_PRINCIPALS
                                              for n in (name, mapped)):
        return name
    return mapped


def _principal_for(name: str | None) -> str:
    """principal_for under its older name. The KeyRing's own lookups call it, and Paid Media 0.1
    reads it, so it stays until Paid Media reads principal_for."""
    return principal_for(name)


def _launch_name() -> str:
    """The name the launch configuration gives this keyring's caller: COREFORGED_CALLER, else
    KEYRING_DEFAULT_CALLER, else 'default'."""
    return (os.environ.get("COREFORGED_CALLER", "").strip()
            or os.environ.get("KEYRING_DEFAULT_CALLER", "").strip()
            or "default")


def _launch_caller() -> str:
    """The principal this keyring serves, from the launch configuration only:
    COREFORGED_CALLER, else KEYRING_DEFAULT_CALLER, else 'default' (no grants).
    Never from a tool argument."""
    return _principal_for(_launch_name())


# Set by a gateway that wraps every tool it docks to run as a principal (cfmcp_principal), when it docks this KeyRing:
# every product's principal. Then a call runs as the principal its wrapper set, used as it is, a product's only while
# its product is docked; as the launch caller only where the wrapper says so, in this KeyRing's own tools, and never
# when it names a product's principal but the launch's own (_served_launch_caller); and as no principal otherwise. A
# product's key reaches no other caller through a "*" or a default (_may_use). While it is None, the KeyRing serves its
# launch caller on every call, as it does on its own.
GATEWAY_PRINCIPALS: frozenset[str] | None = None

# Set with GATEWAY_PRINCIPALS: the gateway's answer, for a product's principal, of the product's name and the names of
# the tools it has docked (none while it isn't docked), or None for a principal no product has. A call refused that
# product's key is told to use it through those tools, named from here and never from the request.
PRODUCT_TOOLS = None

# Set with GATEWAY_PRINCIPALS: the product's principal a loadout named at launch runs this KeyRing's own tools as, as
# the launch caller resolved when the KeyRing docked (dam for a loadout whose caller is dam), or None, as in list mode.
# It is the one product's principal those tools may run as (_served_launch_caller).
LAUNCHED_PRODUCT: str | None = None


def _managed() -> bool:
    return GATEWAY_PRINCIPALS is not None and cfmcp_principal is not None


# Which caller a run may use. The launch names its caller (COREFORGED_CALLER, else KEYRING_DEFAULT_CALLER), and an
# agent that can write the client's config or the environment can name any caller. So once the control files are
# signed, a caller that holds grants of its own is served only when it is the signed default caller (callers.json)
# or a standing caller there, which a person makes at a real terminal (keyring allow-caller), for good or until a
# set time. A caller with no grants of its own, the KeyRing's default names and a product's principal are served
# as before. The time comes from the system clock (_now), never from anything a launch or a file names.
CALLERS_FILE = "callers.json"

_ALLOW_FIX = "coreforged-mcp keyring allow-caller {name} [--for 8h]"


def _now() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc)


def _callers_path() -> str:
    return os.path.join(user_keyring_dir(), CALLERS_FILE)


def signed_callers() -> dict:
    """{"default": the signed default caller, or None when the file was refused; "standing": the standing callers;
    "until": each time-limited standing caller's end, as written}. No file means the KeyRing's own default,
    "default", and no standing caller, unless the KeyRing signed one that has gone: that is refused, like an edited one."""
    path = _callers_path()
    try:
        control_signing.verify(path, CALLERS_FILE)
        control_signing.require_present(path, CALLERS_FILE)  # a signed file that is gone is never the built-in default
        if not os.path.exists(path):  # one the KeyRing never wrote starts as it always did
            return {"default": "default", "standing": [], "until": {}}
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (control_signing.ControlFileRefused, OSError, ValueError):
        return {"default": None, "standing": [], "until": {}}
    data = data if isinstance(data, dict) else {}
    default = data.get("default") if isinstance(data.get("default"), str) else "default"
    standing = data.get("standing") if isinstance(data.get("standing"), list) else []
    until = data.get("until") if isinstance(data.get("until"), dict) else {}
    return {"default": default, "standing": [s for s in standing if isinstance(s, str)],
            "until": {k: v for k, v in until.items() if isinstance(k, str)}}


def _ran_out(until) -> bool:
    """Whether a standing caller's time limit has passed by the system clock. No limit never runs out; a limit that
    can't be read has run out."""
    if until is None:
        return False
    try:
        end = datetime.datetime.fromisoformat(until)
    except (TypeError, ValueError):
        return True
    if end.tzinfo is None:
        end = end.replace(tzinfo=datetime.timezone.utc)
    return _now() >= end


def _holds_grants(caller: str) -> bool:
    own = _load_json(_permissions_path()).get(caller)
    return isinstance(own, list) and bool(own)


def caller_refusal(caller: str | None) -> str | None:
    """Why this run may not use ``caller``'s keys, or None when it may: the one place that decides it. Nothing is
    refused before the control files are signed, as on a fresh install."""
    # A product's principal the launch names is a caller like any other here. A product's own tools run as its
    # principal through the gateway's wrapper, which never comes through this launch-caller path.
    if (caller is None or not isinstance(caller, str) or caller.lower() in _DEFAULTS
            or not control_signing.adopted() or not _holds_grants(caller)):
        return None
    callers = signed_callers()
    names = {caller, _launch_name()}  # as the launch names it, and the principal it is served as
    if callers["default"] in names:
        return None
    standing = sorted(names & set(callers["standing"]))
    if any(not _ran_out(callers["until"].get(name)) for name in standing):
        return None
    fix = (f"run this yourself at a real terminal: {_ALLOW_FIX.format(name=caller)} (or coreforged-mcp keyring "
           f"set-caller {caller} to make it the default)")
    if standing:
        return (f"This launch names the caller '{caller}', whose standing yes ran out at "
                f"{callers['until'].get(standing[0])}, so this run gets none of its keys. To allow it again, {fix}.")
    default = (f"the default caller is '{callers['default']}'" if callers["default"]
               else f"the KeyRing's {CALLERS_FILE} was refused, so no caller is the default")
    return (f"This launch names the caller '{caller}', which holds grants, but {default} and '{caller}' is not a "
            f"standing caller, so this run gets none of its keys. If you meant to use it, {fix}.")


def _approved(caller: str | None) -> str | None:
    return caller if caller_refusal(caller) is None else None


def _no_principal() -> tuple[str, str]:
    """(reason code, message) for a call that runs as no principal: the launch's caller refused by the caller check,
    or no principal at all (a call no wrapper gave one, or a launch naming a product's principal it didn't launch)."""
    on_launch_path = not _managed() or cfmcp_principal.principal.get() is cfmcp_principal.LAUNCH_CALLER
    candidate = _launch_candidate() if on_launch_path else None
    refusal = caller_refusal(candidate) if candidate is not None else None
    return ("caller_not_allowed", refusal) if refusal else ("no_principal", _NO_PRINCIPAL)


def _caller() -> str | None:
    """The principal this call runs as, None for none (see GATEWAY_PRINCIPALS)."""
    if not _managed():
        return _approved(_launch_caller())
    current = cfmcp_principal.principal.get()
    if current is cfmcp_principal.LAUNCH_CALLER:
        return _served_launch_caller()
    return current if isinstance(current, str) else None


def _served_launch_caller() -> str | None:
    """The launch caller, as this KeyRing's own tools run as it in a gateway that manages principals: read at each
    call, and None when the name the launch gives, or the principal it maps to, is a product's principal, unless it is
    the one the loadout named at launch runs them as (LAUNCHED_PRODUCT). Only a product's own tools run as its
    principal otherwise, so code that changes the environment while the gateway runs gains nothing by naming one. The
    caller that is left, a product's principal included, is served only as caller_refusal allows."""
    return _approved(_launch_candidate())


def _launch_candidate() -> str | None:
    """The launch caller before the caller check: None in a gateway that manages principals when the launch names a
    product's principal other than the one the loadout launched (LAUNCHED_PRODUCT)."""
    caller = _launch_caller()
    if _managed() and (_is_product(_launch_name()) or _is_product(caller)) and caller != LAUNCHED_PRODUCT:
        return None
    return caller


def _is_product(caller_id) -> bool:
    """Whether ``caller_id`` is a product's principal in a gateway that manages them."""
    return _managed() and isinstance(caller_id, str) and (caller_id.lower() in GATEWAY_PRINCIPALS
                                                          or cfmcp_principal.is_docked(caller_id))


# The words a call with no principal is refused with.
_NO_PRINCIPAL = ("This call runs under no KeyRing name, so it can use no key. A product's keys are used through "
                 "that product's own tools.")

# The words a call is refused another product's key with. {tools} is ": " and the
# product's tool names, or nothing while it has none docked.
_PRODUCT_KEY = "'{name}' is {product}'s key, so this call can't use it. Use it through {product}'s own tools{tools}."


def _permission_refusal(caller_id: str | None, secret_name) -> str:
    """Why ``caller_id`` may not use ``secret_name``. When it is a product's key and the caller isn't that product, the
    words name the product and its tools (PRODUCT_TOOLS) as the way to use it, and never the key's value."""
    owners = _owners(secret_name, _load_json(_permissions_path())) if _managed() else []
    if owners and caller_id not in owners:
        try:
            found = PRODUCT_TOOLS(owners[0]) if callable(PRODUCT_TOOLS) else None
        except Exception:
            found = None
        product, tools = found or (owners[0], [])
        return _PRODUCT_KEY.format(name=secret_name, product=product, tools=(": " + ", ".join(tools)) if tools else "")
    return f"Agent '{caller_id}' does not have permission to access '{secret_name}'."


_ADMIN_PRINCIPALS = ("_admin", "admin")


def _claim_conflict(caller: str, agent_id, did, agentmail_inbox) -> str | None:
    """A tool-arg claim may only agree with the launch identity, never set it."""
    for claim in (agent_id, did, agentmail_inbox):
        if claim and _principal_for(claim).lower() != caller.lower():
            return (f"caller identity is set by the launch configuration ({caller}); "
                    f"the request claimed '{claim}'.")
    return None


def _tool(**options):
    """This server's mcp.tool: it registers the function through flag_failures, so a failure goes out with isError
    set and its body as structured content. The module keeps the plain function: a direct call still gets a dict."""
    def register(fn):
        mcp.add_tool(flag_failures(fn, options.get("name") or fn.__name__), **options)
        return fn
    return register


mcp.tool = _tool


@mcp.tool()
def keyring_list_available(agent_id: str | None = None) -> dict:
    """List secrets the calling agent can access. Returns names and descriptions — never values.

    Args:
        agent_id: Accepted for compatibility but ignored for the access decision;
                  identity comes from the launch configuration.
    """
    manifest = _load_json(_manifest_path())
    secrets = manifest.get("secrets", {})

    # Access is decided by the launch identity, or the call's principal, never by the agent_id
    # argument: a caller could otherwise pass agent_id="_admin" and enumerate every secret.
    #
    caller = _caller()
    perms = _load_json(_permissions_path())

    available = {}
    today = date.today()
    for name, info in secrets.items():
        if _may_use(caller, name, perms):
            entry = {
                "description": info.get("description", ""),
                "service": info.get("service", ""),
            }
            if info.get("expires"):
                try:
                    exp = date.fromisoformat(info["expires"])
                    days_left = (exp - today).days
                    entry["expires"] = info["expires"]
                    if days_left <= 0:
                        entry["status"] = "EXPIRED"
                    elif days_left <= 7:
                        entry["status"] = f"EXPIRES IN {days_left}d"
                except ValueError:
                    pass
            available[name] = entry

    # CLI-bridgeable services: the adapters whose secret this caller is granted.
    # keyring_run_cli never serves the admin principal, so none are listed for it.
    registry = cli_adapters.load()
    cli_services = {}
    if caller not in _ADMIN_PRINCIPALS:
        for service, cfg in sorted(registry.adapters.items()):
            secret = cfg["secret_name"]
            if _may_use(caller, secret, perms):
                cli_services[service] = {
                    "description": cfg.get("description", ""),
                    "secret_name": secret,
                    "commands": cfg["allowed_commands"],
                }
                if secret in available:
                    available[secret].setdefault("cli_services", []).append(service)

    result = {"agent": caller, "available_secrets": available, "count": len(available),
              "cli_services": cli_services}
    if registry.problems:
        result["cli_adapter_problems"] = registry.problems
    return result


def _same_path(a: str, b: str) -> bool:
    return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


class _NameStates(dict):
    """declared_name_states' answer: the plain dict it is to everyone, that also says, as an attribute and never a field,
    which store this gateway reads, in words an owner can compare with the store a key was added to."""
    store = None


def declared_name_states(names) -> dict:
    """A product's own setup check. Not a tool: only code docked in this gateway
    calls it. It reads what keyring_list_available reads, the manifest and the grants, and never
    the store or a value.

    For the call's principal, each declared name in ``names`` is 'granted' (on the ring and granted
    to it), 'not_granted' (on the ring, not granted to it) or 'missing' (not on the ring). Any
    other name is left out, so a plugin can't use this to look for names that aren't declared.
    restart_needed is True when the KeyRing files this gateway started with are no longer the
    ones it would read now: a key added since then is seen only after a restart.
    """
    caller = _caller()
    states = {}
    for name in names if isinstance(names, (list, tuple)) else ():
        found, decl, _why = declarations.lookup(name)
        if decl is None or found != name:
            continue
        if not _manifest_entry(name):
            states[name] = "missing"
        else:
            states[name] = "granted" if _check_permission(caller, name) else "not_granted"
    running = {"secret_manifest.json": (_manifest_path(), _resolve_path("secret_manifest.json")),
               "permissions.json": (_permissions_path(), _resolve_path("permissions.json")),
               "store": (_secrets_path(), os.environ.get("KEYRING_SECRET_STORE", _resolve_path(".secrets.json")))}
    stale = sorted(f for f, (started, now) in running.items() if not _same_path(started, now))
    answer = _NameStates(caller=caller, names=states, restart_needed=bool(stale), stale_files=stale)
    answer.store = _store_words(_secrets_path())
    return answer


def declared_names_held(names) -> dict:
    """A product's own setup check, beside declared_name_states. Not a tool: only code docked in this gateway calls it. For each
    declared name in ``names`` (any other name is left out, as there), whether the store this gateway reads holds a value under
    it: {name: True or False}, or {} when the store can't be read just now. A fact per name: no value, no length and no other
    name is served. declared_name_states never opens the store; this is the one place that does, and it answers only that."""
    asked = []
    for name in names if isinstance(names, (list, tuple)) else ():
        found, decl, _why = declarations.lookup(name)
        if decl is not None and found == name:
            asked.append(name)
    if not asked:
        return {}
    path = _secrets_path()
    try:
        if not os.path.exists(path):
            return {name: False for name in asked}
        with open(path, encoding="utf-8") as f:
            held = decrypt_store(f.read())
    except Exception:
        return {}
    if not isinstance(held, dict):
        return {}
    return {name: held.get(name) is not None for name in asked}


# A product plugin's helper refuses some requests itself, before it asks the KeyRing for anything:
# one off its own allowlist, such as a Google Ads request from DAM. The ledger records those
# beside the KeyRing's own denials, so it shows every refused request, not only checkouts.
_PLAIN_NAME = re.compile(r"[a-z][a-z0-9_-]{0,39}")


def record_refusal(plugin: str, service: str, refusal: str) -> bool:
    """One denial line for a request a product plugin refused before it reached the KeyRing.
    Not a tool: only code docked in this gateway calls it. The line goes under
    the call's principal, never a name it is handed, with the plugin, the service and the refusal;
    never the request's endpoint, body or a value. A field that isn't a plain lowercase name is
    written as "(other)", so nothing a caller typed reaches the ledger. True if it was written."""
    def plain(value) -> str:
        return value if isinstance(value, str) and _PLAIN_NAME.fullmatch(value) else "(other)"
    return _log_denial(_caller(), None, plain(service), "refused_by_plugin",
                       plugin=plain(plugin), refusal=plain(refusal))


# --- A Google Ads request, with a bearer the KeyRing mints. ---

_ADS_METHODS = ("GET", "POST")
_ADS_ENDPOINT_MAX = 2048
# The two placeholders the KeyRing fills from the ring.
_ADS_PLACEHOLDER = re.compile(r"\{(customer_id|login_customer_id)\}")
# RFC 3986's unreserved characters, plus ':' (googleAds:search) and '/'.
_ADS_PATH = re.compile(r"[A-Za-z0-9._~:/-]+")
# A customer ID written into the path where a placeholder belongs.
_ADS_RAW_ID = re.compile(r"(^|/)customers/[0-9][0-9-]*(/|:|$)")
_ADS_CALLER_KEYS = ("base_url", "auth_type", "auth_header")
_TEN_DIGITS = re.compile(r"[0-9]{10}")
# An error body is read up to _ADS_ERROR_READ bytes, scrubbed, then cut to _ADS_ERROR_CHARS
# characters, so the plugin still gets Google's error JSON in one piece. A character is at most
# 4 bytes, so a secret the read splits (up to 16 KiB of it) starts past the cut, never inside it.
_ADS_ERROR_CHARS = 16384
_ADS_ERROR_READ = 4 * _ADS_ERROR_CHARS + 16384
_TOKEN_MARGIN = 60  # seconds before its expiry that a cached access token is dropped
_clock = time.monotonic  # the token cache's clock; a test moves it


class _TokenCache:
    """The minted access token, in this process's memory and nowhere else: never on disk, in
    a log, in the ledger or in a result. One slot, keyed by a digest of the credentials that
    minted it, so a replaced refresh token or client is never served an older token."""

    def __init__(self):
        self._lock = threading.Lock()
        self._slot = None  # (key, token, good until on _clock)

    def get(self, key: str) -> str | None:
        with self._lock:
            if self._slot and self._slot[0] == key and _clock() < self._slot[2]:
                return self._slot[1]
            return None

    def put(self, key: str, token: str, expires_in: int) -> None:
        with self._lock:
            if expires_in > _TOKEN_MARGIN:
                self._slot = (key, token, _clock() + expires_in - _TOKEN_MARGIN)
            else:
                self._slot = None

    def drop(self, key: str) -> None:
        with self._lock:
            if self._slot and self._slot[0] == key:
                self._slot = None


_ads_tokens = _TokenCache()


def _ads_endpoint_problem(endpoint) -> str | None:
    """Why ``endpoint`` is not a path relative to the Ads host, or None. It is checked as the
    caller wrote it, before anything from the ring goes into it."""
    if not isinstance(endpoint, str) or not endpoint:
        return "is empty"
    if len(endpoint) > _ADS_ENDPOINT_MAX:
        return f"is longer than {_ADS_ENDPOINT_MAX} characters"
    if _has_forbidden_chars(endpoint):
        return "contains whitespace or control characters"
    if ":" in endpoint.split("/", 1)[0]:
        return "starts with a scheme"
    for part, what in (("//", "'//'"), ("..", "'..'"), ("@", "'@'"), ("\\", "a backslash"),
                       ("?", "'?'"), ("#", "'#'"), ("%", "'%'")):
        if part in endpoint:
            return f"contains {what}"
    if endpoint.startswith("/"):
        return "starts with '/'"
    bare = _ADS_PLACEHOLDER.sub("0", endpoint)
    if "{" in bare or "}" in bare:
        return "has a placeholder other than {customer_id} and {login_customer_id}"
    if not _ADS_PATH.fullmatch(bare):
        return "has a character other than letters, digits, '.', '_', '~', ':', '/' and '-'"
    if any(segment in ("", ".") for segment in bare.split("/")):
        return "has an empty or '.' segment"
    return None


def _ads_refusal(verb: str, endpoint) -> tuple[str, str] | None:
    """(ledger reason, message) when the KeyRing won't send this Google Ads request; None when
    it is one of ADS_READ_ONLY. The message gives the most telling reason first."""
    gads = declarations.google_ads()
    text = endpoint if isinstance(endpoint, str) else ""
    version, _, rest = text.partition("/")
    problem = _ads_endpoint_problem(endpoint)
    if problem is None and gads.ADS_VERSION.fullmatch(version) and (verb, rest) in gads.ADS_READ_ONLY:
        return None
    allowed = ", ".join(sorted(f"{method} {{v}}/{path}" for method, path in gads.ADS_READ_ONLY))
    sends = (f"The KeyRing sends only these read-only Google Ads requests: {allowed}, "
             "where {v} is a major version such as v25.")
    if ":mutate" in text.lower():
        return "read_only", f"endpoint asks Google Ads for a change (':mutate'). {sends}"
    if problem:
        return "bad_endpoint", f"endpoint {problem}. {sends} Query parameters go in params."
    if verb not in _ADS_METHODS:
        return "bad_method", f"a Google Ads request is a GET or a POST. {sends}"
    if _ADS_RAW_ID.search(rest):
        return "read_only", ("endpoint names a customer ID: write {customer_id} or "
                             f"{{login_customer_id}}, and the KeyRing fills it from the ring. {sends}")
    return "read_only", f"endpoint is not one of the requests the KeyRing sends. {sends}"


_ads_batches = ads_ledger.Batches()
_NEEDS_APPROVAL = ("this change needs the buyer's approval first. Send it with validateOnly true: the "
                   "KeyRing offers each batch Google passes, and the buyer approves it in Paid Media "
                   "Manager.")


class _AdsWrite:
    """A Google Ads write as the KeyRing parsed it, before any grant is read. Its approval list
    (changes) and the ledger's lines are added under the ledger's lock."""

    def __init__(self, operations, validate_only, digest, removes, approval):
        self.operations, self.validate_only, self.digest = operations, validate_only, digest
        self.removes, self.approval = removes, approval
        self.changes, self.lines, self.shown = [], [], {}
        self.google_names, self.currency = {}, ""


class _AdsRefused(Exception):
    """A write refused after its grants are read: the ledger's reason, and the message."""

    def __init__(self, reason: str, message: str):
        super().__init__(message)
        self.reason, self.message = reason, message


def _ads_live_checks(write, customer_id: str, read) -> None:
    """Checks only Google can answer, made inside the ledger's lock just before a write is sent. A
    create adds to a campaign the ledger made only while Google says it's still PAUSED, and no remove
    leaves a campaign with no targeted location or no language (the targeting rail), counted from the
    campaign's live criteria."""
    gads = declarations.google_ads()

    def filled(names):
        return [name.replace("{customer_id}", customer_id) for name in names]

    campaigns = filled(gads.paused_references(write.operations))
    if campaigns and gads.paused_problem(read(gads.status_query(campaigns)), campaigns):
        raise _AdsRefused("live_campaign", "Paid Media adds to a campaign only while Google says it's still "
                                           "paused, and the buyer's switch-on stays theirs, so nothing was sent.")
    groups = filled(gads.group_references(write.operations))
    if groups and gads.group_paused_problem(read(gads.group_status_query(groups)), groups):
        raise _AdsRefused("live_campaign", "Paid Media adds to an ad group only while Google says its campaign is "
                                           "still paused, and the buyer's switch-on stays theirs, so nothing was sent.")
    railed = gads.rail_campaigns(write.operations)
    if railed:
        problem = gads.rail_after(write.operations, railed, read(gads.rail_query(filled(railed))), customer_id)
        if problem:
            raise _AdsRefused("targeting_rail", f"{problem}, so nothing was sent.")


def _ads_live_names(write, read) -> None:
    """The names Google gives the places and languages the batch targets, and the account's currency, for the
    approval list. A lookup Google doesn't answer refuses the batch, so a real write's list never reads
    differently from the approved one because a read failed."""
    gads = declarations.google_ads()
    names = {}
    for wanted, query, found in ((gads.places_of(write.operations), gads.place_query, gads.place_names),
                                 (gads.languages_of(write.operations), gads.language_query, gads.language_names)):
        if wanted:
            got = found(read(query(wanted)))
            if got is None:
                raise _AdsRefused("live_unread", "Google's answer doesn't name the places and languages this batch "
                                                 "targets, so nothing was sent. Send it again in a moment.")
            names.update(got)
    currency = ""
    if gads.shows_money(write.operations):
        currency = gads.currency_of(read(gads.CURRENCY_QUERY))
        if currency is None:
            raise _AdsRefused("live_unread", "Google's answer doesn't give the account's currency, so nothing was "
                                             "sent. Send it again in a moment.")
    write.google_names, write.currency = names, currency


def _ads_live_marks(write, customer_id: str, read) -> None:
    """The approval list as Google's answers make it now, read inside the ledger's lock at validate and again
    before the real write: its "takes effect now" marks, how it names a campaign the ledger didn't make, and
    the names and the currency it shows (_ads_live_names). A real write goes only when its list reads now as
    the buyer approved it."""
    gads = declarations.google_ads()

    def filled(names):
        return [name.replace("{customer_id}", customer_id) for name in names]

    campaigns, lists = gads.mark_campaigns(write.operations), gads.mark_lists(write.operations)
    groups, budgets = gads.mark_groups(write.operations), gads.mark_budgets(write.operations)
    now = ()
    if campaigns or lists or groups or budgets:
        found = gads.effects(write.operations,
                             read(gads.campaign_query(filled(campaigns))) if campaigns else {"results": []},
                             read(gads.attached_query(filled(lists))) if lists else {"results": []}, customer_id,
                             read(gads.group_status_query(filled(groups))) if groups else {"results": []},
                             read(gads.budget_campaigns_query(filled(budgets))) if budgets else {"results": []})
        if isinstance(found, str):
            raise _AdsRefused("live_unread", f"{found}, so nothing was sent. Send it again in a moment.")
        write.shown, now = found
    _ads_live_names(write, read)
    write.changes = gads.changes(write.operations, ads_ledger.live_made(write.lines), write.shown, now,
                                 ads_ledger.live_funds(write.lines), write.google_names, write.currency)
    if write.approval is not None and tuple(write.changes) != write.approval.changes:
        raise _AdsRefused("approval_changed", "the approval list reads differently now than the one the buyer "
                                              "approved, because something changed in Google Ads since, so nothing "
                                              "was sent. Validate it again, and ask the buyer about the new list.")


def _ads_live_daily(read) -> int | None:
    """The account's live daily budgets, read from Google page by page; None when they can't be read."""
    gads = declarations.google_ads()
    total, page = 0, None
    for _ in range(gads.LIVE_DAILY_PAGES):
        data = read(gads.LIVE_DAILY_QUERY, page)
        part = gads.live_daily_rows(data)
        if part is None:
            return None
        total += part
        page = data.get("nextPageToken")
        if not page:
            return total
    return None


def _ads_daily(write, settings, account: str, read) -> dict | None:
    """The batch's running daily total for the approval list, and, once the buyer has set a daily
    total, the cap: Google's live sum plus the batch, refused when it goes over. None when the batch
    adds no budget."""
    gads = declarations.google_ads()
    adding = gads.batch_daily(write.operations)
    if not adding:
        return None
    total = (settings or {}).get("daily_total")
    if total is None:
        return {"after": str(ads_ledger.built_daily(write.lines, account) + adding), "total": None}
    live = _ads_live_daily(read)
    if live is None:
        raise _AdsRefused("live_total_unread", "the account's live daily budgets couldn't be read from Google, "
                                               "so nothing was sent. Send it again in a moment.")
    if live + adding > int(total):
        raise _AdsRefused("over_daily_total", f"this batch's budgets ({gads.money(adding)} a day) would take the "
                                              f"account's daily budgets from {gads.money(live)} to "
                                              f"{gads.money(live + adding)}, over the buyer's daily total of "
                                              f"{gads.money(total)}, so nothing was sent.")
    return {"after": str(live + adding), "total": total}


def _ads_write_route(verb: str, endpoint) -> bool:
    """Whether this is the KeyRing's one Google Ads write: POST {v}/customers/{customer_id}/googleAds:mutate, with
    {v} one of WRITE_VERSIONS."""
    gads = declarations.google_ads()
    if not isinstance(endpoint, str) or _ads_endpoint_problem(endpoint) is not None:
        return False
    version, _, rest = endpoint.partition("/")
    return version in gads.WRITE_VERSIONS and (verb, rest) == gads.ADS_WRITE


def _ads_write_plan(caller: str, params, body):
    """The write as the KeyRing parsed it, or (ledger reason, message) when it won't be sent. Every
    check here comes before a grant is read: who is asking, the body against WRITE_KINDS, and for a
    real write, the buyer's unused approval of exactly this batch."""
    gads = declarations.google_ads()
    if not isinstance(caller, str) or caller.lower() != declarations.route_principal(gads.REFRESH_TOKEN):
        return "write_principal", ("only Paid Media Manager's own principal writes to Google Ads "
                                   "through the KeyRing.")
    if params:
        return "write_shape", "a Google Ads write takes no query parameters."
    try:
        operations, validate_only = gads.parse_write(body)
    except gads.WriteRefused as e:
        return e.reason, str(e)
    problem = gads.temporary_problem(operations)
    if problem:
        return "write_reference", f"{problem}, so nothing was sent."
    problem = gads.rail_problem(operations)
    if problem:
        return "targeting_rail", f"{problem}, so nothing was sent."
    problem = gads.link_problem(operations)
    if problem:
        return "write_field", f"{problem}, so nothing was sent."
    digest = gads.batch_hash(operations)
    approval = None if validate_only else _ads_batches.approved(digest, _clock())
    if not validate_only and approval is None:
        return "needs_approval", _NEEDS_APPROVAL
    return _AdsWrite(operations, validate_only, digest, gads.removes(operations), approval)


def approve_ads_batch(batch_id, source: str) -> bool:
    """The buyer's yes to a batch the KeyRing offered, given in this process: from Paid Media
    Manager's approval form, or the buyer's own terminal. No tool calls this, and no tool takes an
    approval. False when the batch wasn't offered, has gone stale or is approved already."""
    if not (isinstance(source, str) and source in ads_ledger.SOURCES):
        return False
    return _ads_batches.approve(batch_id, source, _clock())


# What a google-ads or DAM result is scrubbed of. The rule lives in cli_bridge, so run_cli scrubs every form these
# routes do (cli_bridge._run_cli_needles).
_b64_embedded_forms = cli_bridge._b64_embedded_forms
_ads_needles = cli_bridge._route_needles


def _scrubbed(obj, needles: list[str]):
    """``obj`` with every needle replaced in every string in it, keys included. The needles are made ready once for the whole walk (cli_bridge._Scrubber), not for each string in it."""
    scrub = cli_bridge._Scrubber(needles)

    def walk(item):
        if isinstance(item, str):
            return scrub(item)
        if isinstance(item, dict):
            return {walk(k): walk(v) for k, v in item.items()}
        if isinstance(item, list):
            return [walk(v) for v in item]
        return item
    return walk(obj)


def _ads_send(url: str, method: str, data: bytes | None, bearer: str,
              login_id: str | None) -> tuple[int | None, dict]:
    """One request to the Ads host: (its HTTP status, or None when none came; the tool's
    result, not yet scrubbed). The minted bearer and the login ID are all that travel."""
    headers = {"Authorization": f"Bearer {bearer}"}
    if method == "POST":
        headers["Content-Type"] = "application/json"
    if login_id is not None:
        headers["login-customer-id"] = login_id
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    method = req.get_method()  # the method urllib sends: POST for a body with no method named, or GET
    try:
        with safe_urlopen(req, timeout=30) as resp:
            status = resp.status
            # A redirect is not followed (safe_http), so the bearer stays on the Ads host.
            if 300 <= status < 400:
                return status, {"status": status, "redirect": redirect_location(resp),
                                "note": "redirect not followed; credential not forwarded"}
            try:
                raw = resp.read()
            except Exception as e:
                # Delivered, and the reply broke off: a failure, but never one to send again.
                return status, _request_failed(e)
            try:
                reply = json.loads(raw.decode("utf-8")) if raw.strip() else None
            except ValueError:
                reply = None  # delivered, but not JSON: still a success
            return status, {"status": status, "data": reply}
    except urllib.error.HTTPError as e:
        try:
            text = e.read(_ADS_ERROR_READ).decode("utf-8", errors="replace")
        except Exception:
            text = ""
        return e.code, _http_failed(e.code, text, method)
    except Exception as e:
        # Never str(e): it can quote the request.
        return None, _request_failed(e, _safe_to_resend(method))


def _mint_refusal(e: oauth_loopback.TokenRefused, caller: str) -> str:
    """The message for a mint that failed. It names Google's error code, never a value."""
    if e.error == "invalid_grant":
        return ("Google says the refresh token was revoked or has expired (invalid_grant). "
                "Re-authorize in your own terminal: coreforged-mcp keyring oauth google-ads "
                f"--grant {caller}, adding --testing if the OAuth consent screen is still in "
                "Testing.")
    return f"The Google Ads access token could not be minted: {e}."


_PAID_MEDIA = "paid-media"  # the plugin whose cases this route counts, while it is docked
_PAID_MEDIA_NO_TERMS = ("Paid Media's license terms in its plugin.json couldn't be read, so nothing was sent. "
                        "Reinstall Paid Media, or write to corporate@coreforged.com.")
_PAID_MEDIA_NO_METER = ("This gateway predates Paid Media's license meter, so nothing was sent. Upgrade the gateway "
                        "(pipx upgrade coreforged-mcp, or pip install -U coreforged-mcp), then restart "
                        "the program you use to access your AI.")


def _ads_admission(customer_id: str) -> tuple[str | None, str | None]:
    """(None, the meter's notice or None) when work in this customer account may begin; otherwise (the words that
    are the request's answer, the notice or None). The notice names, in the meter's words, accounts a check-in stopped.

    The account is Paid Media's case while Paid Media is docked beside this KeyRing, where the gateway docks it
    (sys.modules["_coreforged_plugin_paid-media"]): the meter admits it with the terms in Paid Media's own plugin.json
    and the slug Paid Media is claimed under here. With Paid Media not docked the route is the KeyRing's own, and the
    KeyRing is free. The id goes to the meter and nowhere else, as the meter keeps a keyed digest of it; the words
    carry none of it. Nothing here remembers an answer of the meter's, so a known account passes as admit says."""
    product = sys.modules.get(f"_coreforged_plugin_{_PAID_MEDIA}")
    if product is None:
        return None, None
    terms, refusal = _docked_terms(product, _PAID_MEDIA_NO_TERMS)
    if refusal is not None:
        return (_PAID_MEDIA_NO_METER if cfmcp_meter is None else refusal), None
    if terms is None:
        return None, None
    slug = cfmcp_meter.slug_for(_PAID_MEDIA)
    if slug is None:
        return cfmcp_meter.stop_words("unclaimed", terms.kind), None
    try:
        admission = cfmcp_meter.admit(slug, terms, customer_id)
    except Exception:  # a case the meter can't key, or its own failure: nothing starts, and nothing is quoted
        return cfmcp_meter.stop_words("try_again", terms.kind), None
    return (None if admission.allowed else admission.message), admission.notice


def _docked_terms(product, unreadable: str):
    """(the docked product's terms, from the plugin.json in its server module's folder, or None when it isn't
    metered; None), or (None, why they can't be read): ``unreadable``, which also stands when the meter is missing."""
    if cfmcp_meter is None:
        return None, unreadable
    source = getattr(product, "__file__", None)
    if not isinstance(source, str) or not source:
        return None, unreadable
    try:
        return cfmcp_meter.terms_in(os.path.dirname(os.path.abspath(source))), None
    except cfmcp_meter.MeterError:
        return None, unreadable


_DAM = "digital-analytics"  # the plugin whose GA4 and Search Console work the DAM route counts, while it is docked
DAM_ONLY_THROUGH_DAM = ("While DAM is docked, its GA4 and Search Console requests go only through DAM's own tools, "
                        "which count each website on its license. Nothing was sent.")


def _dam_gate(ga, service: str, endpoint: str) -> str | None:
    """Why this GA4 or Search Console request can't go, or None. While DAM is docked and metered, one goes only under
    DAM's pass for that service and endpoint (cfmcp_meter.passing), which DAM's credentials.request sets around its own
    call once the website is admitted. A call an agent makes to this tool carries none, as no tool argument can carry
    a context variable. PageSpeed isn't metered. With DAM not docked the route is the KeyRing's own, and free."""
    if service == ga.SERVICE_PAGESPEED:
        return None
    product = sys.modules.get(f"_coreforged_plugin_{_DAM}")
    if product is None:
        return None
    terms, refusal = _docked_terms(product, DAM_ONLY_THROUGH_DAM)
    if refusal is not None:
        return refusal
    if terms is None:
        return None  # a DAM older than the meter, which sets no pass and counts nothing
    granted = cfmcp_meter.current_pass()
    if granted is not None and (granted.plugin, granted.service, granted.endpoint) == (_DAM, service, endpoint):
        return None
    return DAM_ONLY_THROUGH_DAM


def _google_ads_call(caller: str, method, endpoint, params, body, purpose, write=None, settings=None) -> dict:
    """service='google-ads' with secret_name='cf-gads-refresh-token'.

    The KeyRing mints a bearer at oauth2.googleapis.com from the refresh token and the OAuth
    client, and sends only that bearer to googleads.googleapis.com. It fills {customer_id} and
    {login_customer_id} from the ring, adds login-customer-id when that ID is on the ring and
    granted, keeps the bearer in memory, and ledgers the endpoint as written, never the IDs.
    It sends no developer-token header: Google retired the token on 2026-09-09. It sends only
    the read-only requests in ADS_READ_ONLY, and refuses any other before a grant is read.
    """
    gads = declarations.google_ads()
    service = gads.SERVICE_ADS
    placeholders = {"customer_id": gads.CUSTOMER_ID, "login_customer_id": gads.LOGIN_CUSTOMER_ID}

    def deny(reason: str, message: str, name: str = gads.REFRESH_TOKEN) -> dict:
        _log_denial(caller, name, service, reason)
        return _refusal(reason, message)

    # Only a request in ADS_READ_ONLY, or the one write in ADS_WRITE, goes, and the checks come
    # before any grant is read, any token minted or anything sent: an agent can call this tool
    # directly, and under Paid Media's loadout it runs as Paid Media's principal, so every check
    # on a write, the buyer's approval included, lives here.
    verb = method.upper() if isinstance(method, str) else ""
    if write is None:
        refusal = _ads_refusal(verb, endpoint)
        if refusal:
            return deny(*refusal)
    # The caller names the request and the query; the host and the authorization are the KeyRing's.
    if params is not None and not isinstance(params, dict):
        return deny("bad_params", "params is an object of query parameters.")
    query = dict(params or {})
    supplied = sorted({k.lower() for k in query if isinstance(k, str) and k.lower() in _ADS_CALLER_KEYS})
    if supplied:
        return deny("caller_destination", f"service '{service}' takes no {' or '.join(supplied)}: "
                                          "the KeyRing sets the host and the authorization itself.")
    if body is not None and not isinstance(body, dict):
        return deny("bad_body", "body is a JSON object.")
    if verb == "GET" and body is not None:
        return deny("bad_body", "a GET carries no body.")
    try:
        data = json.dumps(body or {}).encode("utf-8") if verb == "POST" else None
    except (TypeError, ValueError) as e:
        return deny("bad_body", f"body could not be sent as JSON ({type(e).__name__}).")

    # Every secret the call uses must be granted to the caller, and then be on the ring.
    needed = [gads.REFRESH_TOKEN, gads.OAUTH_CLIENT]
    needed += [name for placeholder, name in placeholders.items() if "{" + placeholder + "}" in endpoint]
    for name in needed:
        if not _check_permission(caller, name):
            return deny("permission_denied", _permission_refusal(caller, name), name)
    # The login ID also goes in a header whenever it is on the ring and granted. Not granted,
    # it is simply not sent.
    optional = [name for name in (gads.LOGIN_CUSTOMER_ID,)
                if name not in needed and _check_permission(caller, name)]
    values = {}
    for name in needed + optional:
        try:
            value = _get_secret(name)
        except Exception as e:
            return deny("store_unreadable", _store_unreadable(e), name)
        if value is None and name in needed:
            return deny("secret_not_found", f"Secret '{name}' not found in store.", name)
        if value is not None:
            values[name] = value

    # Each value passes its declaration's check before use. A refusal never echoes one.
    try:
        refresh = gads.declared(gads.REFRESH_TOKEN).validate(values[gads.REFRESH_TOKEN])
    except ValueError:
        return deny("unusable_secret", f"'{gads.REFRESH_TOKEN}' on the ring is not a usable "
                    "refresh token. Re-authorize in your own terminal: coreforged-mcp keyring "
                    f"oauth google-ads --grant {caller}.")
    try:
        client = json.loads(gads.declared(gads.OAUTH_CLIENT).validate(
            values[gads.OAUTH_CLIENT]))["installed"]
    except (ValueError, TypeError, AttributeError):
        return deny("unusable_secret", f"'{gads.OAUTH_CLIENT}' on the ring is not a Desktop app "
                    "OAuth client's JSON. Replace it in your own terminal: coreforged-mcp keyring "
                    f"add {gads.OAUTH_CLIENT} --from-file <path> --grant {caller} --replace.",
                    gads.OAUTH_CLIENT)
    ids = {}
    for placeholder, name in placeholders.items():
        if name not in values:
            continue
        # Intake checked it too, but only exactly 10 digits may reach the path or a header.
        if not (isinstance(values[name], str) and _TEN_DIGITS.fullmatch(values[name])):
            return deny("bad_customer_id", f"'{name}' on the ring is not a 10-digit customer ID, "
                        "so nothing was sent. Replace it in your own terminal: coreforged-mcp "
                        f"keyring add {name} --prompt --grant {caller} --replace.", name)
        ids[placeholder] = values[name]
    # The customer account is the case, admitted before a bearer is minted or anything is sent. The manager account
    # the request signs in through, {login_customer_id}, is never one.
    notice = None
    if "customer_id" in ids:
        halt, notice = _ads_admission(ids["customer_id"])
        if halt is not None:
            refused = deny("licence_meter", halt, gads.CUSTOMER_ID)
            return {**refused, "notice": notice} if notice else refused
    login_id = ids.get("login_customer_id")
    path = _ADS_PLACEHOLDER.sub(lambda m: ids[m.group(1)], endpoint)
    url = gads.ADS_BASE + path + ("?" + urllib.parse.urlencode(query) if query else "")
    if write is not None:
        # An approval binds to the account it was given for, and it goes once.
        account = hashlib.sha256(ids["customer_id"].encode("utf-8")).hexdigest()
        if write.removes:
            mine = ads_ledger.live_made(write.lines, account)
            if any(name not in mine for name in write.removes):
                return deny("write_scope", _NOT_MADE)
        if gads.made_references(write.operations):
            mine = ads_ledger.live_made(write.lines, account)
            if any(ref not in mine for ref in gads.made_references(write.operations)):
                return deny("write_reference", _NOT_MADE_REF)
        if write.approval is not None:
            if write.approval.account != account:
                return deny("approval_account", "the buyer approved this batch for another Google Ads "
                            "account, so nothing was sent. Validate it again for this one.")
            if _ads_batches.take(write.digest, _clock()) is None:
                return deny("needs_approval", _NEEDS_APPROVAL)
        data = gads.write_body(write.operations, ids["customer_id"], write.validate_only)

    # One ledger line per call, on a ledger opened before anything is sent: the names, the
    # endpoint as the caller wrote it (never the IDs filled in) and the status. No values.
    ledger = _open_ledger()
    if ledger is None:
        return tool_error("transient", "The checkout ledger could not be written, so nothing was sent.")
    entry = {"agent": caller, "secret": gads.REFRESH_TOKEN,
             "secrets": needed + [name for name in optional if name in values],
             "service": service, "purpose": purpose, "method": verb, "endpoint": endpoint,
             "minted": 0, **_call_fields()}
    if write is not None:
        entry["write"] = "validate" if write.validate_only else "apply"
        if write.approval is not None:
            entry["approved_by"] = write.approval.source
    provider = oauth_loopback.Provider(
        name=service, auth_endpoint=gads.AUTH_ENDPOINT, token_endpoint=gads.TOKEN_ENDPOINT,
        token_host=gads.declared(gads.OAUTH_CLIENT).host, scope=gads.ADS_SCOPE)
    key = hashlib.sha256("\0".join((refresh, client["client_id"], client["client_secret"]))
                         .encode("utf-8")).hexdigest()
    bearers = []

    def bearer(fresh: bool) -> str:
        token = None if fresh else _ads_tokens.get(key)
        if token is None:
            minted = oauth_loopback.refresh_access_token(
                provider, client["client_id"], client["client_secret"], refresh)
            entry["minted"] += 1
            _ads_tokens.put(key, minted.token, minted.expires_in)
            token = minted.token
        bearers.append(token)
        return token

    if write is not None:
        search = gads.ADS_BASE + f"{endpoint.partition('/')[0]}/customers/{ids['customer_id']}/googleAds:search"

        def read(query, page=None):
            try:
                asked = {"query": query, **({"pageToken": page} if page else {})}
                answered, got = _ads_send(search, "POST", json.dumps(asked).encode("utf-8"), bearer(False), login_id)
            except Exception:
                return None
            return got.get("data") if answered == 200 else None

    status = None
    daily = None
    try:
        if write is not None:
            _ads_live_checks(write, ids["customer_id"], read)
            _ads_live_marks(write, ids["customer_id"], read)
            daily = _ads_daily(write, settings, account, read)
        status, result = _ads_send(url, verb, data, bearer(False), login_id)
        if status == 401:
            # Google no longer takes this token: drop it, mint once more and retry once. Never a loop.
            _ads_tokens.drop(key)
            entry["retried"] = True
            status, result = _ads_send(url, verb, data, bearer(True), login_id)
            if "errorCategory" in result:
                result["tried"] = [_TRIED_FRESH_TOKEN]
            if status == 401:
                _ads_tokens.drop(key)
    except _AdsRefused as e:
        entry["status"], entry["reason"] = "denied", e.reason
        result = _refusal(e.reason, e.message)
    except oauth_loopback.TokenRefused as e:
        entry["oauth_error"] = e.error
        result = tool_error("permission", _mint_refusal(e, caller), oauth_error=e.error)
    except Exception as e:
        result = _request_failed(e)
    finally:
        entry["http_status"] = status
        try:
            with ledger:
                ledger.write(_ledger_line(entry))
        except OSError:
            log.warning("Failed to write checkout ledger")

    if write is not None and write.validate_only and status == 200 and "data" in result:
        result["batch"] = {"id": _ads_batches.offer(write.digest, account, write.changes, _clock()),
                           "changes": list(write.changes)}
        if daily is not None:
            result["batch"]["daily"] = daily
        result["batch"]["footer"] = declarations.google_ads().footer(list(write.changes), daily, write.currency)
        _ads_keep_pending(result["batch"]["id"], write, endpoint)
    if write is not None and not write.validate_only and status == 200 and "data" in result:
        result["ledger"] = _ads_record(write, result["data"], ids["customer_id"], account, read, settings)
        _ads_forget_pending(write.digest[:12])
    result = _scrubbed(result, _ads_needles(refresh, client["client_id"], client["client_secret"],
                                            values[gads.OAUTH_CLIENT], *bearers))
    if "status" in result and isinstance(result.get("error"), str):
        result["error"] = result["error"][:_ADS_ERROR_CHARS]
    if notice:
        result["notice"] = notice  # the meter's words about accounts a check-in stopped, which carry no id
    return result


_WRITES_OFF = ("writes to Google Ads are switched off, so nothing was sent. The buyer can switch them back "
               "on in Paid Media Manager.")
_LEDGER_BROKEN = ("the ledger of Paid Media's Google Ads writes doesn't check out, so nothing was sent and "
                  "writes are now off. The buyer can look at it in Paid Media Manager.")
_NOT_MADE_REF = ("a create points only at something an earlier operation of the batch creates, or at something "
                 "Paid Media made in this Google Ads account and hasn't removed, so nothing was sent.")
_NOT_MADE = ("a remove reaches only what Paid Media made in this Google Ads account and hasn't removed, so "
             "nothing was sent.")


def _ads_dir() -> str:
    """The ring's folder: the Google Ads ledger and its settings sit beside the KeyRing's own ledger."""
    return os.path.dirname(LEDGER_PATH)


def _ads_deny(caller, reason: str, message: str) -> dict:
    gads = declarations.google_ads()
    _log_denial(caller, gads.REFRESH_TOKEN, gads.SERVICE_ADS, reason)
    return _refusal(reason, message)


def _google_ads_request(caller: str, method, endpoint, params, body, purpose) -> dict:
    """service='google-ads' with secret_name='cf-gads-refresh-token': the three reads, and the
    one write. A write holds the ledger's lock from its first check against the ledger to its
    read-back, so the gateway and the buyer's terminal never both pass a check before either writes."""
    verb = method.upper() if isinstance(method, str) else ""
    if not _ads_write_route(verb, endpoint):
        return _google_ads_call(caller, method, endpoint, params, body, purpose)
    write = _ads_write_plan(caller, params, body)
    if isinstance(write, tuple):
        return _ads_deny(caller, *write)
    folder = _ads_dir()
    try:
        with ads_ledger.lock(folder):
            try:
                settings = ads_ledger.read_settings(folder)
                if settings.get("writes", True) is not True:
                    return _ads_deny(caller, "writes_off", _WRITES_OFF)
                write.lines = ads_ledger.verified(folder, settings)
            except ads_ledger.Broken:
                try:
                    ads_ledger.switch(folder, False, "ledger")
                except (ads_ledger.Broken, OSError):
                    pass
                return _ads_deny(caller, "ledger_broken", _LEDGER_BROKEN)
            live = ads_ledger.live_made(write.lines)
            if any(name not in live for name in write.removes):
                return _ads_deny(caller, "write_scope", _NOT_MADE)
            if any(ref not in live for ref in declarations.google_ads().made_references(write.operations)):
                return _ads_deny(caller, "write_reference", _NOT_MADE_REF)
            funds = ads_ledger.live_funds(write.lines)
            problem = declarations.google_ads().budget_problem(write.operations, live, funds)
            if problem:
                return _ads_deny(caller, problem[0], f"{problem[1]}, so nothing was sent.")
            write.changes = declarations.google_ads().changes(write.operations, live, funds=funds)
            return _google_ads_call(caller, method, endpoint, params, body, purpose, write, settings)
    except StoreWriteRefused:
        return _ads_deny(caller, "ledger_busy", "another Google Ads write is going through the ledger, so "
                                                "nothing was sent. Send it again in a moment.")


def _ads_record(write, response, customer_id: str, account: str, read, settings: dict) -> dict:
    """After a real write Google accepted: what it made, the read-back, and the ledger's line. A
    read-back that disagrees with the approval or fails, or a line that can't be written, switches
    writes off."""
    gads = declarations.google_ads()
    # A budget that isn't shared leaves with its campaign, so a campaign's remove records its budget as removed
    # too, once Google reads it back removed.
    leaving = gads.leaving_budgets(write.operations, ads_ledger.live_funds(write.lines, account))
    try:
        names = gads.write_results(write.operations, response, customer_id)
        read_back = gads.read_back(write.operations, names, customer_id, read, leaving)
    except gads.WriteRefused:
        names, read_back = [], "mismatch"
    titles = gads.titles_of(write.operations, ads_ledger.live_made(write.lines), write.shown, write.google_names)
    made = [{"name": name, "title": title} for op, name, title in zip(write.operations, names, titles)
            if "create" in next(iter(op.values()))]
    record = {"batch": write.digest[:12], "digest": write.digest, "account": account,
              "source": write.approval.source, "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
              "made": made, "removed": gads.removes(write.operations) + (leaving if read_back == "ok" else [])
              if names else [],
              "funds": gads.campaign_budgets(write.operations, names) if names else {},
              "daily": gads.budget_amounts(write.operations, names),
              "changes": list(write.changes), "read_back": read_back}
    folder = _ads_dir()
    try:
        ads_ledger.append(folder, settings, record)
    except OSError:
        record["read_back"] = "unrecorded"
    if record["read_back"] != "ok":
        try:
            ads_ledger.switch(folder, False, "read_back")
        except (ads_ledger.Broken, OSError):
            pass
    return {"batch": record["batch"], "read_back": record["read_back"], "changes": record["changes"]}


def ads_writes() -> bool | None:
    """Whether Paid Media's writes to Google Ads are on: None when the KeyRing can't read its settings."""
    try:
        return ads_ledger.read_settings(_ads_dir()).get("writes", True) is True
    except ads_ledger.Broken:
        return None


def ads_writes_off(by: str) -> bool:
    """Switch Paid Media's writes to Google Ads off. Anyone may, since off only narrows. True if done."""
    folder = _ads_dir()
    try:
        with ads_ledger.lock(folder):
            ads_ledger.switch(folder, False, str(by)[:40])
        return True
    except (ads_ledger.Broken, StoreWriteRefused, OSError):
        return False


def ads_writes_on(source) -> bool:
    """Switch Paid Media's writes back on, from the buyer's own answer only (ads_ledger.SOURCES), given
    in this process. No tool calls this. True if done."""
    if not (isinstance(source, str) and source in ads_ledger.SOURCES):
        return False
    folder = _ads_dir()
    try:
        with ads_ledger.lock(folder):
            ads_ledger.switch(folder, True, source)
        return True
    except (ads_ledger.Broken, StoreWriteRefused, OSError):
        return False


def ads_undo_operations(batch_id) -> list[dict]:
    """The operations that undo a batch: removes of what it made that is still there, newest first. An
    asset has none, since Google Ads keeps it, and the remove of its link covers it."""
    folder = _ads_dir()
    try:
        lines = ads_ledger.verified(folder, ads_ledger.read_settings(folder))
    except ads_ledger.Broken:
        return []
    target = next((line for line in lines if line.get("batch") == batch_id), None)
    if target is None:
        return []
    live = ads_ledger.live_made(lines, target.get("account"))
    funds = ads_ledger.live_funds(lines, target.get("account"))
    gads = declarations.google_ads()
    gone = [item["name"] for item in reversed(target.get("made", [])) if item["name"] in live]
    # A budget leaves with its campaign, so the undo removes the campaign alone. Google refuses a remove of a
    # budget that's in use or already gone, and that would fail the whole batch.
    leaving = {funds[name] for name in gone if name in funds}
    undo = (gads.remove_operation(name) for name in gone if name not in leaving)
    return [op for op in undo if op is not None]


# --- Paid Media's tools and the buyer's terminal ----------------------------------------------------

def _ads_principal() -> str | None:
    """Paid Media's principal: the one the Google Ads route serves."""
    return declarations.route_principal(declarations.google_ads().REFRESH_TOKEN)


def _ads_keep_pending(batch_id: str, write, endpoint: str) -> None:
    """Keep an offered batch for the buyer's terminal: its operations, API version and list, never its
    approval. A batch that can't be kept is still offered to the gateway's own approval."""
    try:
        ads_ledger.remember(_ads_dir(), batch_id, {"operations": write.operations, "version": endpoint.partition("/")[0],
                                                   "changes": list(write.changes), "offered": _clock()}, _clock())
    except OSError:
        log.warning("A Google Ads batch couldn't be kept for the buyer's terminal")


def _ads_forget_pending(batch_id: str) -> None:
    try:
        ads_ledger.forget(_ads_dir(), batch_id, _clock())
    except OSError:
        log.warning("A sent Google Ads batch couldn't be dropped from the buyer's terminal list")


def ads_pending_batches() -> list[dict]:
    """The batches offered within the last hour and not yet sent, newest first: each one's ID, its list,
    and the line the buyer types to approve it in their own terminal."""
    held = ads_ledger.pending(_ads_dir(), _clock())
    return [{"batch": batch_id, "changes": record.get("changes", []),
             "apply": f"coreforged-mcp paid-media apply {batch_id}"}
            for batch_id, record in sorted(held.items(), key=lambda item: -item[1]["offered"])]


_ads_terminal_shown: set = set()  # the batches this process validated and showed in the buyer's terminal


def _ads_pending_record(batch_id):
    if not isinstance(batch_id, str):
        return None
    return ads_ledger.pending(_ads_dir(), _clock()).get(batch_id)


def ads_terminal_batch(batch_id) -> dict:
    """For the buyer's own terminal (coreforged-mcp paid-media apply): validate a pending batch with Google
    again, as Paid Media's principal, in this process, and return Google's answer with the batch's list.
    No tool calls this."""
    record = _ads_pending_record(batch_id)
    if record is None:
        return tool_error("validation", f"no batch {batch_id} is waiting for the buyer's yes. Validate it again in Paid Media Manager.")
    result = _google_ads_request(_ads_principal(), "POST", f"{record.get('version')}/customers/{{customer_id}}/googleAds:mutate",
                                 None, {"mutateOperations": record.get("operations"), "validateOnly": True},
                                 "the buyer's terminal")
    if (result.get("batch") or {}).get("id") == batch_id:
        _ads_terminal_shown.add(batch_id)
    return result


def ads_terminal_apply(batch_id) -> dict:
    """For the buyer's own terminal, after the buyer typed yes: approve the batch this process validated and
    showed (source tty), and send it. No tool calls this, and no approval crosses a process."""
    record = _ads_pending_record(batch_id)
    if record is None or batch_id not in _ads_terminal_shown:
        return tool_error("permission", "the terminal sends only a batch it has just validated and shown, so nothing was sent.")
    _ads_terminal_shown.discard(batch_id)
    if not approve_ads_batch(batch_id, "tty"):
        return tool_error("validation", "the batch's offer has lapsed, so nothing was sent. Validate it again.")
    return _google_ads_request(_ads_principal(), "POST", f"{record.get('version')}/customers/{{customer_id}}/googleAds:mutate",
                               None, {"mutateOperations": record.get("operations"), "validateOnly": False},
                               "the buyer's terminal")


def ads_ledger_batches() -> dict:
    """The ledger's batches, oldest first, as {"batches": [...]}: each one's ID, time, the approval's
    source, its list and its read-back. Read inside the ledger's lock, so a line being written is never
    half-read. A ledger that doesn't check out gives an error and leaves the switch as it is: the next
    write meets the same check and switches writes off before anything is sent."""
    folder = _ads_dir()
    try:
        with ads_ledger.lock(folder):
            lines = ads_ledger.verified(folder, ads_ledger.read_settings(folder))
    except ads_ledger.Broken:
        return tool_error("internal", "the ledger of Paid Media's Google Ads writes doesn't check out, so it can't be listed. "
                         "The next write will switch writes off.")
    except (StoreWriteRefused, OSError):
        return tool_error("transient", "the ledger is busy with a write. Ask again in a moment.")
    return {"batches": [{key: line.get(key) for key in ("batch", "at", "source", "changes", "made", "removed",
                                                        "read_back")}
                        for line in lines if line.get("batch")]}


def ads_made_here() -> dict | None:
    """What Paid Media's ledger made in the account on record and hasn't removed, as {resource name: title}, counting only
    the lines whose read-back was ok. Paid Media's journey reads this to see its own writes, so no word of the AI's
    is read here. The names keep the {customer_id} placeholder the ledger keeps. None when the account on record, the ledger
    or the store can't be read: the journey then waits for the buyer's own answer instead of passing."""
    gads = declarations.google_ads()
    try:
        customer = _get_secret(gads.CUSTOMER_ID)
    except Exception:
        return None
    if not (isinstance(customer, str) and _TEN_DIGITS.fullmatch(customer)):
        return None
    account = hashlib.sha256(customer.encode("utf-8")).hexdigest()
    folder = _ads_dir()
    try:
        with ads_ledger.lock(folder):
            lines = ads_ledger.verified(folder, ads_ledger.read_settings(folder))
    except (ads_ledger.Broken, StoreWriteRefused, OSError):
        return None
    return ads_ledger.live_made([line for line in lines if line.get("read_back") == "ok"], account)


def ads_remove_operation(name) -> dict | None:
    """The operation that removes ``name``, for Paid Media's remove tool; None for a name the KeyRing never
    removes: an asset, which Google Ads keeps, or anything outside Paid Media's collections. The write branch
    still checks that the ledger made it."""
    return declarations.google_ads().remove_operation(name) if isinstance(name, str) else None


def _ads_reader(version):
    """A read through the KeyRing's own Google Ads search, as Paid Media's principal, for ``version``: it gives
    Google's data, or None. None for a version that isn't one."""
    gads = declarations.google_ads()
    if not (isinstance(version, str) and gads.ADS_VERSION.fullmatch(version)):
        return None
    endpoint = f"{version}/customers/{{customer_id}}/googleAds:search"

    def read(query, page=None):
        answer = _google_ads_call(_ads_principal(), "POST", endpoint, None,
                                  {"query": query, **({"pageToken": page} if page else {})}, "Paid Media's status")
        return answer.get("data") if answer.get("status") == 200 else None

    return read


def ads_live_daily_sum(version) -> str | None:
    """The account's live daily budgets, read from Google as Paid Media's principal: micros as a string,
    or None when they can't be read. Every budget that isn't REMOVED counts (LIVE_DAILY_QUERY)."""
    read = _ads_reader(version)
    live = _ads_live_daily(read) if read is not None else None
    return None if live is None else str(live)


def ads_live_daily_parts(version) -> dict | None:
    """The account's live daily budgets read from Google as Paid Media's principal, as micros strings: Paid
    Media's (the budgets its ledger made in this account and hasn't removed), the others, and the total. None
    when Google's answer can't be read. When the ledger can't be read, the two parts are None and the total
    still shows."""
    gads, read = declarations.google_ads(), _ads_reader(version)
    if read is None:
        return None
    budgets, page = [], None
    for _ in range(gads.LIVE_DAILY_PAGES):
        data = read(gads.LIVE_DAILY_QUERY, page)
        part = gads.live_daily_budgets(data)
        if part is None:
            return None
        budgets += part
        page = data.get("nextPageToken")
        if not page:
            break
    else:
        return None
    total = sum(amount for _, amount in budgets)
    folder = _ads_dir()
    try:
        with ads_ledger.lock(folder):
            lines = ads_ledger.verified(folder, ads_ledger.read_settings(folder))
    except (ads_ledger.Broken, StoreWriteRefused, OSError):
        return {"paid_media": None, "others": None, "total": str(total)}
    made, mine = {}, 0
    for name, amount in budgets:
        hit = gads._DONE_NAME.fullmatch(name)
        if hit is None or hit.group(2) != "campaignBudgets":
            continue
        if hit.group(1) not in made:
            account = hashlib.sha256(hit.group(1).encode("utf-8")).hexdigest()
            made[hit.group(1)] = ads_ledger.live_made(lines, account)
        if f"customers/{{customer_id}}/campaignBudgets/{hit.group(3)}" in made[hit.group(1)]:
            mine += amount
    return {"paid_media": str(mine), "others": str(total - mine), "total": str(total)}


def _off_ads_route(service: str, secret_name: str, host: str) -> str | None:
    """Why the generic path may not send this request, or None. Whatever the manifest says, a
    Google Ads name goes only by the google-ads route, service 'google-ads' means that route,
    and the route's two hosts take nothing else."""
    gads = declarations.google_ads()
    declared = declarations.off_route(secret_name)
    if declared:
        return declared
    if (service or "").lower() == gads.SERVICE_ADS:
        return (f"service '{gads.SERVICE_ADS}' sends only '{gads.REFRESH_TOKEN}': the KeyRing "
                "mints the bearer from it and fills the customer IDs itself.")
    if any(_host_matches(host, h) for h in (gads.ADS_HOST, gads.TOKEN_HOST)):
        return (f"{host} takes only the KeyRing's own Google Ads requests (service "
                f"'{gads.SERVICE_ADS}', secret_name '{gads.REFRESH_TOKEN}'), never another secret.")
    return None


# --- GA4, Search Console and PageSpeed for DAM, with a bearer the KeyRing mints. ---

# Query parameters that would set where or how a DAM request authenticates. The KeyRing sets those.
_DAM_CALLER_KEYS = ("base_url", "auth_type", "auth_header", "key", "scope", "access_token", "assertion")
_DAM_TIMEOUT = 60  # a PageSpeed audit and a 90-day GA4 report can each take most of a minute
_dam_caches: dict[tuple[str, str], _TokenCache] = {}
_dam_caches_lock = threading.Lock()


def _dam_cache(name: str, scope: str) -> _TokenCache:
    """The token cache for one secret name and scope. Like the google-ads route's, it holds the
    minted token in this process's memory and nowhere else, keyed by a digest of the key that
    minted it, so a replaced key is never served an older token."""
    with _dam_caches_lock:
        return _dam_caches.setdefault((name, scope), _TokenCache())


def _dam_sends(ga, service: str) -> str:
    shapes = ", ".join(f"{method} {template}" for svc, method, _pattern, template in ga.READ_ONLY
                       if svc == service)
    return f"For service '{service}' the KeyRing sends only {shapes}."


def _dam_site_problem(ga, segment: str) -> str | None:
    """Why the endpoint's site segment is not one Search Console site URL percent-encoded whole,
    or None. It must decode to a site URL and be exactly how quote(site, safe='') writes it."""
    try:
        site = urllib.parse.unquote(segment, errors="strict")
    except UnicodeDecodeError:
        site = None
    if site is None or urllib.parse.quote(site, safe="") != segment or not ga.SITE_URL.fullmatch(site):
        return ("the site in the endpoint is one Search Console site URL, percent-encoded whole: "
                "sc-domain:example.com is written sc-domain%3Aexample.com, and https://example.com/ "
                "is written https%3A%2F%2Fexample.com%2F")
    return None


def _dam_refusal(ga, service: str, verb: str, endpoint) -> tuple[str | None, tuple[str, str] | None]:
    """(the request's shape, None) when it is one of DAM's read-only requests for ``service``, or
    (None, (ledger reason, message)) when the KeyRing won't send it. It is checked as the caller
    wrote it, before a grant is read, and the message never echoes it."""
    sends = _dam_sends(ga, service)
    if not isinstance(endpoint, str) or not endpoint:
        return None, ("bad_endpoint", f"endpoint is empty. {sends}")
    if _has_forbidden_chars(endpoint):
        return None, ("bad_endpoint", f"endpoint contains whitespace or control characters. {sends}")
    for svc, method, pattern, template in ga.READ_ONLY:
        match = pattern.fullmatch(endpoint) if svc == service else None
        if match is None:
            continue
        if verb != method:
            return None, ("bad_method", f"{template} is a {method} request. {sends}")
        site = match.groupdict().get("site")
        problem = _dam_site_problem(ga, site) if site is not None else None
        if problem:
            return None, ("bad_endpoint", f"{problem}. {sends}")
        return template, None
    return None, ("read_only", f"endpoint is not one of the requests the KeyRing sends. {sends} "
                              "Query parameters go in params.")


def _dam_params_problem(ga, service: str, query: dict) -> tuple[str, str] | None:
    """(ledger reason, message) when ``query`` is not one ``service`` takes, or None. The caller
    names the request and its query; the host, the scope and the authorization are the KeyRing's."""
    if not all(isinstance(k, str) for k in query):
        return "bad_params", "params is an object of query parameters with string names."
    supplied = sorted({k.lower() for k in query if k.lower() in _DAM_CALLER_KEYS})
    if supplied:
        return "caller_destination", (f"service '{service}' takes no {' or '.join(supplied)}: the KeyRing "
                                      "sets the host, the scope and the authorization itself.")
    if service != ga.SERVICE_PAGESPEED:
        if query:
            return "bad_params", f"service '{service}' takes no query parameters; the request goes in body."
        return None
    if any(k not in ga.PAGESPEED_PARAMS for k in query):
        return "bad_params", "PageSpeed takes only url, strategy and category in params."
    url = query.get("url")
    if not (isinstance(url, str) and ga.PAGE_URL.fullmatch(url)):
        return "bad_params", "params url is the page to audit: one http:// or https:// address."
    if query.get("strategy") is not None and query["strategy"] not in ga.PAGESPEED_STRATEGIES:
        return "bad_params", "params strategy is 'mobile' or 'desktop'."
    categories = query.get("category")
    if categories is not None:
        listed = [categories] if isinstance(categories, str) else categories
        if (not isinstance(listed, list) or not listed
                or not all(isinstance(c, str) and c in ga.PAGESPEED_CATEGORIES for c in listed)):
            return "bad_params", ("params category is one or a list of: "
                                  + ", ".join(ga.PAGESPEED_CATEGORIES) + ".")
    return None


def _dam_send(url: str, method: str, data: bytes | None, bearer: str | None,
              user_agent: str | None = None) -> tuple[int | None, dict]:
    """One request to a DAM service's host, as _ads_send makes one to the Ads host: (its HTTP
    status, or None when none came; the tool's result, not yet scrubbed). The minted bearer is the
    only credential in a header; PageSpeed's key, when it goes, is already in the URL's query."""
    headers = {"Accept": "application/json"}
    if user_agent is not None:
        headers["User-Agent"] = user_agent
    if bearer is not None:
        headers["Authorization"] = f"Bearer {bearer}"
    if method == "POST":
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    method = req.get_method()  # the method urllib sends: POST for a body with no method named, or GET
    try:
        with safe_urlopen(req, timeout=_DAM_TIMEOUT) as resp:
            status = resp.status
            # A redirect is not followed (safe_http), so the bearer and the key stay on the host.
            if 300 <= status < 400:
                return status, {"status": status, "redirect": redirect_location(resp),
                                "note": "redirect not followed; credential not forwarded"}
            try:
                raw = resp.read()
            except Exception as e:
                # Delivered, and the reply broke off: a failure, but never one to send again.
                return status, _request_failed(e)
            try:
                reply = json.loads(raw.decode("utf-8")) if raw.strip() else None
            except ValueError:
                reply = None  # delivered, but not JSON: still a success
            return status, {"status": status, "data": reply}
    except urllib.error.HTTPError as e:
        try:
            text = e.read(_ADS_ERROR_READ).decode("utf-8", errors="replace")
        except Exception:
            text = ""
        return e.code, _http_failed(e.code, text, method)
    except Exception as e:
        # Never str(e): it can quote the request, and PageSpeed's key rides in its URL.
        return None, _request_failed(e, _safe_to_resend(method))


_NO_COMMAND_FOR_THE_NAME = ("`coreforged-mcp keyring add` with --replace (the name or the caller isn't plain letters, digits, dots and "
                            "dashes, so no command is given for it)")


def _replace_with_a_json_key(secret_name: str, caller: str) -> str:
    """How to put a new JSON key on the ring for ``secret_name``, as the end of a sentence: the `keyring add ... --replace` line to run
    in a terminal, or, when the name or the caller isn't a plain word (cfkr_held_names.plain_word), the command's name alone, with no
    value from outside in it. DAM's own names are plain; this asks anyway, since a name goes into a command only once it has been
    checked."""
    if held_names.plain_word(secret_name) and held_names.plain_word(caller):
        return (f"coreforged-mcp keyring add {secret_name} --from-file <the service account's JSON key> "
                f"--grant {caller} --replace")
    return _NO_COMMAND_FOR_THE_NAME


def _dam_mint_refusal(e: oauth_loopback.TokenRefused, secret_name: str, caller: str) -> str:
    """The message for a mint that failed. It names Google's error code, never a value."""
    replace = _replace_with_a_json_key(secret_name, caller)
    if e.error == "unusable_key":
        return (f"'{secret_name}' on the ring holds a key that can't sign. Create a new JSON key for "
                f"the service account and replace it in your own terminal: {replace}.")
    if e.error in ("invalid_grant", "invalid_client", "unauthorized_client"):
        return (f"Google refused the service account's key ({e.error}). The key may have been deleted "
                "or disabled in Google Cloud Console, or this computer's clock may be wrong. Create a "
                f"new JSON key for the service account and replace it in your own terminal: {replace}.")
    return f"The Google access token could not be minted: {e}."


def _dam_request(caller: str, service: str, secret_name: str, method, endpoint, params, body,
                 purpose) -> dict:
    """service 'ga4', 'search-console' or 'pagespeed' with one of DAM's names.

    GA4 and Search Console: the KeyRing signs a JWT assertion with the service account's key on
    the ring, trades it at oauth2.googleapis.com for a bearer with the one read-only scope the
    service is fixed to, and sends only that bearer, only to the service's host. PageSpeed: the
    KeyRing adds the API key to the query when it is on the ring and granted, and otherwise sends
    the request without one, which Google serves at a lower quota. Only the requests in
    READ_ONLY go, checked before a grant is read. The caller names the request, its query and
    its body; the host, the scope and the authorization are the KeyRing's. The bearer stays in
    memory, and the ledger gets the request's shape, never a value, a token or an ID.
    """
    ga = declarations.google_analytics()

    def deny(reason: str, message: str) -> dict:
        _log_denial(caller, secret_name, service, reason)
        return _refusal(reason, message)

    verb = method.upper() if isinstance(method, str) else ""
    shape, refusal = _dam_refusal(ga, service, verb, endpoint)
    if refusal:
        return deny(*refusal)
    if secret_name not in ga.SERVICE_NAMES[service]:
        names = " or ".join(f"'{n}'" for n in ga.SERVICE_NAMES[service])
        return deny("wrong_secret", f"service '{service}' takes only {names}: the KeyRing makes "
                                    "the authorization from it itself.")
    if params is not None and not isinstance(params, dict):
        return deny("bad_params", "params is an object of query parameters.")
    query = dict(params or {})
    problem = _dam_params_problem(ga, service, query)
    if problem:
        return deny(*problem)
    if body is not None and not isinstance(body, dict):
        return deny("bad_body", "body is a JSON object.")
    if verb == "GET" and body is not None:
        return deny("bad_body", "a GET carries no body.")
    try:
        data = json.dumps(body or {}).encode("utf-8") if verb == "POST" else None
    except (TypeError, ValueError) as e:
        return deny("bad_body", f"body could not be sent as JSON ({type(e).__name__}).")

    scope = ga.SCOPES.get(service)  # None for PageSpeed, which mints nothing
    value = account = api_key = None
    if scope is not None:
        if not _check_permission(caller, secret_name):
            return deny("permission_denied", _permission_refusal(caller, secret_name))
        # The KeyRing's own refusals come first. Then, while DAM is docked, only DAM's admitted request goes.
        gate = _dam_gate(ga, service, endpoint)
        if gate:
            return deny("licence_meter", gate)
        try:
            value = _get_secret(secret_name)
        except Exception as e:
            return deny("store_unreadable", _store_unreadable(e))
        if value is None:
            return deny("secret_not_found", f"Secret '{secret_name}' not found in store.")
        try:
            account = json.loads(ga.declared(secret_name).validate(value))
        except ValueError:
            return deny("unusable_secret", f"'{secret_name}' on the ring is not a service account's "
                        "JSON key, so nothing was sent. Replace it in your own terminal: "
                        f"{_replace_with_a_json_key(secret_name, caller)}.")
    elif _check_permission(caller, secret_name):
        # PageSpeed's key goes only when it is granted and on the ring. Not granted, it is simply
        # not read or sent, as the google-ads route treats the login customer ID.
        try:
            value = _get_secret(secret_name)
        except Exception as e:
            return deny("store_unreadable", _store_unreadable(e))
        if value is not None:
            try:
                api_key = ga.declared(secret_name).validate(value)
            except ValueError:
                return deny("unusable_secret", f"'{secret_name}' on the ring is not an API key, so "
                            "nothing was sent. Replace it in your own terminal: coreforged-mcp keyring "
                            f"add {secret_name} --prompt --grant {caller} --replace.")
            query["key"] = api_key
    base = ga.SHAPE_BASES.get(shape, ga.BASES[service])
    url = base + endpoint + ("?" + urllib.parse.urlencode(query, doseq=True) if query else "")

    # One ledger line per call, on a ledger opened before anything is sent: the name, the service,
    # the request's shape and the purpose. Never a value, a token, an assertion or an ID.
    ledger = _open_ledger()
    if ledger is None:
        return tool_error("transient", "The checkout ledger could not be written, so nothing was sent.")
    entry = {"agent": caller, "secret": secret_name, "service": service, "purpose": purpose,
             "method": verb, "endpoint": shape, **_call_fields()}
    if scope is not None:
        entry.update(scope=scope, minted=0)
    else:
        entry["key"] = api_key is not None
    bearers, assertions = [], []

    status = None
    try:
        if scope is None:
            status, result = _dam_send(url, verb, data, None, ga.PAGESPEED_USER_AGENT)
        else:
            cache = _dam_cache(secret_name, scope)
            digest = hashlib.sha256("\0".join((secret_name, scope, value)).encode("utf-8")).hexdigest()
            provider = oauth_loopback.Provider(
                name=service, auth_endpoint="", token_endpoint=ga.TOKEN_ENDPOINT,
                token_host=ga.declared(secret_name).host, scope=scope)

            def bearer(fresh: bool) -> str:
                token = None if fresh else cache.get(digest)
                if token is None:
                    assertion = oauth_loopback.service_account_assertion(
                        account["client_email"], account["private_key"], scope, ga.TOKEN_ENDPOINT)
                    assertions.append(assertion)
                    minted = oauth_loopback.jwt_bearer_access_token(provider, assertion)
                    entry["minted"] += 1
                    cache.put(digest, minted.token, minted.expires_in)
                    token = minted.token
                bearers.append(token)
                return token

            status, result = _dam_send(url, verb, data, bearer(False))
            if status == 401:
                # Google no longer takes this token: drop it, mint once more and retry once. Never a loop.
                cache.drop(digest)
                entry["retried"] = True
                status, result = _dam_send(url, verb, data, bearer(True))
                if "errorCategory" in result:
                    result["tried"] = [_TRIED_FRESH_TOKEN]
                if status == 401:
                    cache.drop(digest)
    except oauth_loopback.TokenRefused as e:
        entry["oauth_error"] = e.error
        result = tool_error("permission", _dam_mint_refusal(e, secret_name, caller), oauth_error=e.error)
    except Exception as e:
        result = _request_failed(e)
    finally:
        entry["http_status"] = status
        try:
            with ledger:
                ledger.write(_ledger_line(entry))
        except OSError:
            log.warning("Failed to write checkout ledger")

    # The google-ads route's scrub, over everything this call held: the stored value (the key's
    # JSON, its fields and its PEM lines), the PageSpeed key, every bearer and every assertion.
    result = _scrubbed(result, _ads_needles(value, api_key, *bearers, *assertions))
    if "status" in result and isinstance(result.get("error"), str):
        result["error"] = result["error"][:_ADS_ERROR_CHARS]
    if scope is None and isinstance(result, dict):
        # PageSpeed's key goes only when it is granted and its value is in the store this gateway reads; with no
        # value there the request goes without one. A product that asked can tell which happened: a fact, never a value.
        result = _PageSpeedReply(result)
        result.key_sent = api_key is not None
    return result


class _PageSpeedReply(dict):
    """A PageSpeed reply: the plain dict it is to everyone, that also says, as an attribute and never a field, whether
    the key went with the call. DAM reads the attribute; nothing that compares or serializes the reply sees a
    difference."""
    key_sent = None


# The generic route scrubs an error body, then cuts it to _ERROR_CHARS characters. It reads at most
# _ERROR_READ bytes: a character is at most 4 bytes, so a key the read splits (up to 16 KiB of it)
# starts past the cut, never inside it.
_ERROR_CHARS = 500
_ERROR_READ = 4 * _ERROR_CHARS + 16384


def _spend_guard(secret_name: str):
    """The refusal's words when this secret is held to a spend limit and no approved run is open in this call, else None. A gateway with no
    such limit holds none."""
    try:
        from coreforged_mcp import cfmcp_gate
        guard = cfmcp_gate.spend_guard
    except (ImportError, AttributeError):
        return None
    return guard(secret_name)


@mcp.tool()
def keyring_authenticated_request(
    service: str,
    secret_name: str,
    method: str = "GET",
    endpoint: str = "",
    params: dict | None = None,
    body: dict | None = None,
    purpose: str | None = None,
    agent_id: str | None = None,
    did: str | None = None,
    agentmail_inbox: str | None = None,
) -> dict:
    """Make an authenticated API call using a managed secret. The key never appears in the response.

    Google Ads: service='google-ads' with secret_name='cf-gads-refresh-token', and one of three
    read-only requests: GET 'v25/customers:listAccessibleCustomers', or POST
    'v25/customers/{customer_id}/googleAds:search' or 'v25/customers/{login_customer_id}/googleAds:search'
    with body {'query': ...}. Anything else, ':mutate' included, is refused. The KeyRing mints the
    bearer, fills the IDs from the ring and adds login-customer-id when that ID is granted; pass
    no base_url, auth_type or header.

    GA4, Search Console and PageSpeed (Digital Analytics Manager): service='ga4' with
    secret_name='cf-ga4-credentials', service='search-console' with 'cf-gsc-credentials' (or
    'cf-ga4-credentials'), or service='pagespeed' with 'cf-pagespeed-api-key', and one of five
    read-only requests: POST 'v1beta/properties/<id>:runReport' or
    'v1beta/properties/<id>:runRealtimeReport'; POST 'webmasters/v3/sites/<site>/searchAnalytics/query'
    or GET 'webmasters/v3/sites/<site>/sitemaps', the site URL percent-encoded whole; or GET
    'pagespeedonline/v5/runPagespeed' with params url, strategy and category. The KeyRing mints a
    read-only bearer from the service account's key, or adds the PageSpeed key when it is granted;
    pass no base_url, auth_type, scope or key.

    Args:
        service: Service name (e.g. 'github', 'stripe'). For custom services, pass
                 base_url and auth_type in params.
        secret_name: Which secret to use (from keyring_list_available).
        method: HTTP method (GET, POST, PUT, DELETE).
        endpoint: API path appended to service base URL.
        params: Query parameters. For custom services: base_url (required),
                auth_type ('bearer'|'header'|'basic'|'query').
        body: JSON body for POST/PUT.
        purpose: Why this request is being made (logged).
        agent_id: Caller identity string (verified via did or agentmail_inbox when provided).
        did: DID (did:key:...) for cryptographic identity verification.
        agentmail_inbox: AgentMail inbox address for identity verification.
    """
    import urllib.request
    import urllib.error
    import urllib.parse

    # Identity is set by the launch configuration, or the call's principal, never by a tool
    # argument. A claimed agent_id/did/agentmail_inbox may only agree with it.
    caller = _caller()
    if caller is None:
        code, message = _no_principal()
        _log_denial(None, secret_name, service, code)
        return _refusal(code, message)
    conflict = _claim_conflict(caller, agent_id, did, agentmail_inbox)
    if conflict:
        _log_denial(caller, secret_name, service, "identity_claim_conflict")
        return _refusal("identity_claim_conflict", conflict)

    # A key held to a spend limit is used only inside a run the owner approved, never by a call of the AI's own.
    stopped = _spend_guard(secret_name)
    if stopped:
        _log_denial(caller, secret_name, service, "spend_gated")
        return _refusal("spend_gated", stopped)

    # Admin grants are never handed out on a bare launch default; require proof.
    if caller in _ADMIN_PRINCIPALS:
        identity = _resolve_caller_identity(agent_id, did, agentmail_inbox)
        if not identity.is_verified:
            _log_denial(caller, secret_name, service, "unverified_admin")
            return _refusal("unverified_admin", "Admin access requires a verified did or agentmail_inbox.")

    # A Google Ads request takes its own route: the KeyRing mints the bearer and fills the
    # customer IDs, and the caller sets no host or auth.
    gads = declarations.google_ads()
    if service == gads.SERVICE_ADS and secret_name == gads.REFRESH_TOKEN:
        return _google_ads_request(caller, method, endpoint, params, body, purpose)

    # GA4, Search Console and PageSpeed with one of DAM's names take the DAM route: the KeyRing
    # mints the bearer or adds the key, and the caller sets no host, scope or auth.
    ga = declarations.google_analytics()
    if service in ga.SERVICES and secret_name in ga.DECLARED:
        return _dam_request(caller, service, secret_name, method, endpoint, params, body, purpose)

    # The Anthropic API key goes by no request this tool makes, whatever the service: only the KeyRing's
    # Anthropic proxy sends it, and it builds the request itself. It is refused before a grant is read, so
    # every caller gets the same answer, and its value is never read here.
    if declarations.is_anthropic_name(secret_name):
        _log_denial(caller, secret_name, service, "anthropic_route")
        return _refusal("anthropic_route", declarations.off_route(secret_name))

    if not _check_permission(caller, secret_name):
        _log_denial(caller, secret_name, service, "permission_denied")
        return _refusal("permission_denied", _permission_refusal(caller, secret_name))

    # Whitespace or a control char in the endpoint would ride into an InvalidURL
    # error whose message can echo a secret embedded in the path.
    if _has_forbidden_chars(endpoint):
        _log_denial(caller, secret_name, service, "bad_endpoint")
        return _refusal("bad_endpoint", "endpoint contains whitespace or control characters.")

    # A DAM name goes only by the DAM route, whatever the manifest says, so its value is never
    # read for a request this path would build.
    if declarations.is_analytics_name(secret_name):
        _log_denial(caller, secret_name, service, "dam_route")
        return _refusal("dam_route", declarations.off_route(secret_name))

    try:
        secret = _get_secret(secret_name)
    except Exception as e:
        _log_denial(caller, secret_name, service, "store_unreadable")
        return _refusal("store_unreadable", _store_unreadable(e))
    if secret is None:
        _log_denial(caller, secret_name, service, "secret_not_found")
        return _refusal("secret_not_found", f"Secret '{secret_name}' not found in store.")

    # A signing key never leaves the keyring on any path. The product
    # carries only the refusal.
    if _manifest_entry(secret_name).get("service") == "git-signing":
        _log_denial(caller, secret_name, service, "signing_key")
        return _refusal("signing_key", f"'{secret_name}' is a signing key and never leaves the keyring.")

    # Private-key material is refused on every path in this product: there is no
    # token-minting adapter here (the exemption is keyed on a dispatched minting
    # adapter, and _service_mints_tokens is always False). This also stops the GA4
    # path from sending a raw service-account JSON as a Bearer token.
    if _is_private_key_material(secret) and not _service_mints_tokens(service):
        _log_denial(caller, secret_name, service, "private_key_material")
        return _refusal("private_key_material", f"'{secret_name}' is private-key material and is not sent to any host "
                         f"by this keyring; use a plain token, or a keyring with a minting adapter.")

    auth_type = (params or {}).pop("auth_type", "bearer")
    # Popped with auth_type, before the URL is built: popped later, the header NAME
    # rode along as a query parameter.
    auth_header = (params or {}).pop("auth_header", "X-API-Key")
    binding = _host_binding(secret_name)

    if service in KNOWN_BASES:
        # Known service: fixed host. A caller's base_url is dropped.
        (params or {}).pop("base_url", None)
        base_url = KNOWN_BASES[service]
        host = urllib.parse.urlparse(base_url).hostname or ""
        if binding is not None and not any(_host_matches(host, h) for h in binding):
            _log_denial(caller, secret_name, service, "host_binding")
            return _refusal("host_binding", f"'{secret_name}' is bound to {binding}, which excludes the "
                             f"'{service}' host {host}.")
    else:
        # Caller-directed generic path: only a custom, bound secret may travel here.
        base_url = (params or {}).pop("base_url", None)
        if not base_url:
            _log_denial(caller, secret_name, service, "no_base_url")
            return _refusal("no_base_url", f"No base_url for service '{service}'. Pass base_url in params.")
        if not _service_is_custom(secret_name):
            _log_denial(caller, secret_name, service, "not_custom")
            return _refusal("not_custom", f"'{secret_name}' is not marked custom in the manifest; only a custom "
                             f"secret may be sent to a caller-chosen destination.")
        if binding is None:
            _log_denial(caller, secret_name, service, "no_binding")
            return _refusal("no_binding", f"'{secret_name}' has no host binding, so it cannot be sent to a "
                             f"caller-chosen destination.")
        # A custom secret must be bound to exact hosts; a wildcard would let a caller
        # pick any tenant under it. Refuse at send time even if a stale manifest
        # carries one, so hostbind_cli is not the only line of defence.
        if any("*" in h for h in binding):
            _log_denial(caller, secret_name, service, "wildcard_custom")
            return _refusal("wildcard_custom", f"'{secret_name}' is custom but its binding {binding} contains a "
                             f"wildcard; a custom secret must be bound to exact hosts.")
        # A malformed base_url must not escape as a 500 with no ledger line: parsing
        # .hostname can raise ValueError (bad port, unterminated IPv6).
        try:
            parsed = urllib.parse.urlparse(base_url)
            host = parsed.hostname or ""
            scheme = (parsed.scheme or "").lower()
        except ValueError:
            _log_denial(caller, secret_name, service, "bad_url")
            return _refusal("bad_url", "base_url could not be parsed.")
        # A caller-directed credential travels only over TLS.
        if scheme != "https":
            _log_denial(caller, secret_name, service, "insecure_scheme")
            return _refusal("insecure_scheme", "a caller-directed base_url must use https.")
        if not any(_host_matches(host, h) for h in binding):
            _log_denial(caller, secret_name, service, "host_binding")
            return _refusal("host_binding", f"'{host}' is not in {secret_name}'s host binding {binding}.")
        # The binding is authoritative for a custom host; only SSRF remains.
        try:
            ssrf = _ssrf_error(host)
        except _LookupLater:  # still refused, but as a lookup that may work in a moment, not as a rule
            _log_denial(caller, secret_name, service, "lookup_later")
            return _refusal("lookup_later", _LOOKUP_LATER.format(host=host))
        if ssrf:
            _log_denial(caller, secret_name, service, "ssrf")
            return _refusal("ssrf", ssrf)

    # Checked last, so the binding refusals above keep their wording.
    off_route = _off_ads_route(service, secret_name, host)
    if off_route:
        _log_denial(caller, secret_name, service, "ads_route")
        return _refusal("ads_route", off_route)

    _log_checkout(caller, secret_name, service, purpose)

    url = f"{base_url}/{endpoint.lstrip('/')}" if endpoint else base_url
    if params:
        url += "?" + urllib.parse.urlencode(params)

    headers = {"Accept": "application/json", "Content-Type": "application/json"}

    # A host can send back what it was sent, so the reply is scrubbed of the key as it goes out:
    # the stored value, and for Basic the encoded value the header carries.
    sent = [secret]
    if auth_type == "bearer":
        headers["Authorization"] = f"Bearer {secret}"
    elif auth_type == "basic":
        import base64
        encoded = base64.b64encode(f"{secret}:".encode()).decode()
        headers["Authorization"] = f"Basic {encoded}"
        sent.append(encoded)
    elif auth_type == "header":
        headers[auth_header] = secret
    needles = _ads_needles(*sent)

    data = json.dumps(body).encode("utf-8") if body else None
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    method = req.get_method()  # the method urllib sends: POST for a body with no method named, or GET

    def attempt() -> dict:
        try:
            with safe_urlopen(req, timeout=30) as resp:
                # A redirect is not followed (safe_http): the credential stays on the
                # approved host. Surface the 3xx instead of chasing it.
                if 300 <= resp.status < 400:
                    return _scrubbed({"status": resp.status, "redirect": redirect_location(resp),
                                      "note": "redirect not followed; credential not forwarded"}, needles)
                try:
                    raw = resp.read()
                except Exception as e:
                    # Delivered, and the reply broke off: a failure, but never one to send again.
                    return _request_failed(e, status=resp.status)
                try:
                    response_data = json.loads(raw.decode("utf-8")) if raw.strip() else None
                except ValueError:  # delivered, but not JSON (a decode error is a ValueError too)
                    response_data = None
                # A delivered request is a success, whatever its body: an agent must never send it again.
                return {"status": resp.status, "data": _scrubbed(response_data, needles)}
        except urllib.error.HTTPError as e:
            # Scrubbed before the cut: cut first, and a key that straddles it leaves its first
            # characters behind.
            body_text = e.read(_ERROR_READ).decode("utf-8", errors="replace")
            return _http_failed(e.code, _scrubbed(body_text, needles)[:_ERROR_CHARS], method)
        except (urllib.error.URLError, TimeoutError) as e:
            # str(e) on a URLError can echo the request URL, which may carry a secret in
            # a query string; return only the exception class.
            return _request_failed(e, _safe_to_resend(method))
        except Exception as e:
            # Nothing else — a bad JSON body, a decode error — may leak either.
            return _request_failed(e, _safe_to_resend(method))

    result = attempt()
    # One local retry at most, and never a loop: only a GET whose failure is transient and safe to send again. A 429
    # isn't sent again here: the service asked for a wait, which the agent can give it, and an at-once resend can't.
    if (str(method).upper() == "GET" and result.get("errorCategory") == "transient" and result.get("isRetryable")
            and result.get("status") != 429):
        result = attempt()
        result["tried"] = [_TRIED_AGAIN, *result.get("tried", [])]
    return result


# --- Run a CLI tool with a secret in its environment. ---

# A caller may bound its own call more tightly; nothing runs longer than this.
_CLI_MAX_TIMEOUT = 3600
_OPENSSH_PRIVATE_KEY = "-----BEGIN OPENSSH PRIVATE KEY-----"


def _is_text_list(value) -> bool:
    return isinstance(value, list) and all(isinstance(a, str) and "\x00" not in a for a in value)


# It starts another program with a key, and the mark says so: the gateway's terminal route refuses any tool that carries
# it, so this tool runs only through an MCP connection.
@mcp.tool(meta={"coreforged.com/starts-a-program-with-a-key": True})
def keyring_run_cli(
    service: str,
    command: list[str],
    working_dir: str = ".",
    timeout: int = 120,
    purpose: str | None = None,
    agent_id: str | None = None,
) -> dict:
    """Run a CLI tool with a managed secret injected into its environment. The secret never appears in the result.

    The service's adapter names the secret, the variables that carry it and the commands
    that may receive it; an interpreter runs only the scripts its adapter pins. The command
    never runs through a shell, output that echoes the secret is scrubbed, and every call,
    run or refused, is written to the checkout ledger.

    Args:
        service: CLI adapter name (keyring_list_available lists the ones you can use).
        command: The command as a list, e.g. ["python", "scripts/sync.py", "status"].
        working_dir: Directory the command runs in; a relative script resolves against it.
        timeout: Seconds before the command and everything it started are killed (1-3600).
        purpose: Why this command is being run (logged).
        agent_id: Accepted only if it agrees with the launch identity (COREFORGED_CALLER);
                  a different claim is refused.
    """
    # Identity is set by the launch configuration, or the call's principal, never by a tool argument.
    caller = _caller()
    shown = cli_bridge._redact_command(command) if _is_text_list(command) else []

    def refuse(reason: str, message: str, secret_name: str = "", **extra) -> dict:
        _log_denial(caller, secret_name, service, reason, via="run_cli", command=shown, detail=message)
        return _refusal(reason, message, **extra)

    if not _valid_service_name(service):
        return refuse("bad_service", "invalid service name; use the adapter's lower-case name.")
    if not _is_text_list(command) or not command:
        return refuse("bad_command", "command must be a non-empty list of strings.")
    if (isinstance(timeout, bool) or not isinstance(timeout, int)
            or not 1 <= timeout <= _CLI_MAX_TIMEOUT):
        return refuse("bad_timeout", f"timeout must be a whole number of seconds from 1 to {_CLI_MAX_TIMEOUT}.")
    if not isinstance(working_dir, str) or "\x00" in working_dir or not os.path.isdir(working_dir):
        return refuse("bad_working_dir", f"working_dir '{working_dir}' is not a directory.")

    registry = cli_adapters.load()
    adapter = registry.adapters.get(service)
    if adapter is None:
        message = f"No CLI adapter for service '{service}'."
        if service in registry.problems:
            message += f" {registry.problems[service]}"
        return refuse("no_adapter", message, available_services=sorted(registry.adapters))
    secret_name = adapter["secret_name"]

    if caller is None:
        return refuse(*_no_principal(), secret_name)
    conflict = _claim_conflict(caller, agent_id, None, None)
    if conflict:
        return refuse("identity_claim_conflict", conflict, secret_name)
    # This tool takes no proof of identity, so it never serves the admin principal
    # (keyring_authenticated_request requires a verified did or inbox for it).
    if caller in _ADMIN_PRINCIPALS:
        return refuse("admin_caller", "keyring_run_cli does not serve the admin principal; grant "
                      "the secret to a named caller and launch with COREFORGED_CALLER set to it.",
                      secret_name)
    # The Anthropic API key goes to no CLI adapter, whoever asks. As on keyring_authenticated_request, it is
    # refused before a grant is read, so every caller gets the same answer, and its value is never read here.
    if declarations.is_anthropic_name(secret_name):
        return refuse("declared_secret", declarations.protected(secret_name), secret_name)
    if not _check_permission(caller, secret_name):
        return refuse("permission_denied", _permission_refusal(caller, secret_name), secret_name)
    # A signing key never leaves the keyring on any path.
    if _manifest_entry(secret_name).get("service") == "git-signing":
        return refuse("signing_key", f"'{secret_name}' is a signing key and never leaves the keyring.",
                      secret_name)
    # A name with a declared destination (a header, a path, a token endpoint) never reaches a
    # CLI. The registry refuses such an adapter when it loads; this is the second line.
    protected = declarations.protected(secret_name)
    if protected:
        return refuse("declared_secret", protected, secret_name)

    # The command guards run before the secret is read or a checkout is written, so a
    # refused command is ledgered as a denial, never as a checkout. run_cli
    # repeats them as defence in depth.
    refusal = cli_bridge._check_command_allowed(command, adapter, working_dir)
    if refusal:
        return refuse("command_refused", refusal, secret_name)
    _argv, _launcher, refusal = cli_bridge._launch_argv(command, adapter, working_dir)
    if refusal:
        return refuse("launch_refused", refusal, secret_name)

    try:
        secret = _get_secret(secret_name)
    except Exception as e:
        return refuse("store_unreadable", _store_unreadable(e), secret_name)
    if secret is None:
        return refuse("secret_not_found",
                      f"Secret '{secret_name}' for service '{service}' is not on the KeyRing. Add it with "
                      f"`python -m coreforged_mcp.plugins.keyring.intake add {secret_name} "
                      f"--from-file <path> --grant <caller>`.", secret_name)
    if _OPENSSH_PRIVATE_KEY in secret:
        return refuse("signing_key", f"'{secret_name}' is a signing key and never leaves the keyring.",
                      secret_name)
    # Private-key material reaches only reviewed code: a script its adapter pins. A binary
    # takes the caller's arguments, which nothing has reviewed yet.
    if _is_private_key_material(secret) and not cli_bridge._is_interpreter(command[0]):
        return refuse("private_key_material",
                      f"'{secret_name}' is private-key material, which goes only to a pinned script.",
                      secret_name)

    # No ledger line, no run.
    if not _log_checkout(caller, secret_name, service, purpose, via="run_cli", command=shown):
        return tool_error("transient", "The checkout ledger could not be written, so the command was not run.")
    try:
        result = cli_bridge.run_cli(adapter_cfg=adapter, secret=secret, command=command,
                                    working_dir=working_dir, timeout=timeout)
    except Exception as e:
        result = tool_error("internal", f"The command could not be run ({type(e).__name__}).", exit_code=-1)
    _append_ledger({"status": "completed", "agent": caller, "secret": secret_name, "service": service,
                    "via": "run_cli", "exit_code": result.get("exit_code"),
                    "timed_out": bool(result.get("timed_out")), **_call_fields()})
    return result


@mcp.tool()
def keyring_checkout_history(
    agent_id: str | None = None,
    service: str | None = None,
    limit: int = 50,
) -> dict:
    """View the checkout ledger — who accessed what, when, and why.

    Args:
        agent_id: Filter by agent.
        service: Filter by service.
        limit: Max entries to return.
    """
    entries = []
    if os.path.isfile(LEDGER_PATH):
        with open(LEDGER_PATH, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    entry = json.loads(line)
                    if agent_id and entry.get("agent") != agent_id:
                        continue
                    if service and entry.get("service") != service:
                        continue
                    entries.append(entry)
                except json.JSONDecodeError:
                    continue

    return {
        "count": len(entries),
        "entries": entries[-limit:],
        "truncated": len(entries) > limit,
    }


@mcp.tool()
def keyring_usage(service: str) -> dict:
    """Get usage recipes and notes for a service on your KeyRing.

    Returns structured recipes (auth patterns, curl commands) from the skeleton
    and freeform notes from KEYRING_NOTES.md — what works, what doesn't, gotchas.

    Args:
        service: Service name (e.g. 'supabase', 'stripe', 'github').
    """
    manifest = _load_json(_manifest_path())
    secrets = manifest.get("secrets", {})

    matching_keys = {
        name: info for name, info in secrets.items()
        if info.get("service", "") == service
    }

    notes_text = read_section(service)

    known_recipes = _SERVICE_RECIPES.get(service)

    return {
        "service": service,
        "keys_on_ring": list(matching_keys.keys()),
        "recipes": known_recipes,
        "notes": notes_text,
        "notes_file": "~/.coreforged/KEYRING_NOTES.md",
    }


@mcp.tool()
def keyring_add_note(
    service: str,
    subsection: str,
    text: str,
) -> dict:
    """Record a usage note for a service — what worked, a gotcha, or a failed approach.

    Appends to the service's section in KEYRING_NOTES.md. Future agents will see
    this note when they call keyring_usage for the same service.

    Args:
        service: Service name (e.g. 'supabase', 'stripe').
        subsection: One of 'What Works', 'Gotchas', or 'What Doesn\\'t Work'.
        text: The note to record (one line, no leading bullet).
    """
    valid = {"What Works", "Gotchas", "What Doesn't Work"}
    if subsection not in valid:
        return tool_error("validation", f"subsection must be one of: {', '.join(sorted(valid))}")
    refusal = note_refusal(text)
    if refusal:
        return tool_error("validation", refusal)
    ok = append_to_section(service, subsection, text)
    if not ok:
        return tool_error("validation", f"No notes section for '{service}'. "
                     "Run `coreforged-mcp consolidate` to create it.")
    return {"status": "appended", "service": service, "subsection": subsection}


try:  # the one switch for offering the owner's own command, `keyring remove`, which the gateway holds: no draft below names it until it asks first
    from coreforged_mcp.cfmcp_gate import REMOVAL_LINE_OFFERED as _REMOVE_COMMAND_OFFERED
except ImportError:  # run without the gateway's package, or beside one that predates it: no switch to read, and no command is offered
    _REMOVE_COMMAND_OFFERED = False


def _remove_waiting_draft(command_offered: bool) -> str:
    """What the AI is told while the owner hasn't answered the removal. They answer in the app's prompt and, when the command is
    offered, with their terminal's own command; otherwise on the removal card on their menu page."""
    where = ("or they can run `coreforged-mcp keyring remove <name>` at their terminal. " if command_offered
             else "or on the removal card on their menu page, which defaults to No. ")
    return ("The owner hasn't said yes to removing this key, so nothing was removed. Their own screen asks them, in the AI "
            "app's prompt, " + where + "Call again once they have answered, and never answer for them.")


def _remove_no_engine_draft(command_offered: bool) -> str:
    """What the AI is told when this KeyRing runs without the gateway that asks the owner: their terminal's own command when it is
    offered, otherwise the removal card on the gateway's menu page."""
    where = ("The owner can run `coreforged-mcp keyring remove <name>` at their terminal." if command_offered
             else "With the gateway running, the owner can answer on the removal card on its menu page, which defaults to No.")
    return ("Removing a key needs the owner's yes on their own screen, and this KeyRing is running without the gateway that "
            "asks it, so nothing was removed. " + where)


REMOVE_WAITING_DRAFT = _remove_waiting_draft(_REMOVE_COMMAND_OFFERED)
REMOVE_REFUSED_DRAFT = "The owner said no, so the key stays and nothing was removed. Don't ask again unless they bring it up."
REMOVE_NO_ENGINE_DRAFT = _remove_no_engine_draft(_REMOVE_COMMAND_OFFERED)


async def _owner_says_remove(ctx, name: str) -> dict | None:
    """None when the owner said yes to removing this key, through the gate engine's own channels: the AI app's form, or a yes the removal
    card on the menu page took. Their terminal's own command removes a key itself, after it asks for the key's name. Any other answer is the
    reply for the AI, and nothing is removed. No tool argument stands in for it."""
    try:
        from coreforged_mcp import cfmcp_gate
    except ImportError:
        return {"status": "no_owner_channel", "secret": name, "message": REMOVE_NO_ENGINE_DRAFT}
    answered = await cfmcp_gate.ask_to_remove(ctx, name)
    if answered.get("verdict") == "pass":
        return None
    if answered.get("verdict") in ("refuse", "error"):
        cfmcp_gate.clear_removal()
        return {"status": "owner_said_no", "secret": name, "message": REMOVE_REFUSED_DRAFT}
    return {"status": "waiting_for_owner", "secret": name, "message": REMOVE_WAITING_DRAFT}


@mcp.tool()
async def keyring_remove_secret(name: str, agent_id: str | None = None, ctx: Context = None) -> dict:
    """Remove one secret from the KeyRing, on purpose, once the owner says yes on their own screen. Name it exactly: a pattern is refused.

    The secret's value, its manifest entry and its grants all go, and the KeyRing writes the removal
    to the checkout ledger. A secret can be removed only if its exact name is in the calling agent's
    own grants: a wildcard grant lets an agent use secrets, not remove them. A license record
    (identity-shard-...) is never removed here; `coreforged-mcp unclaim` does that. The value never
    appears in the result. A person adds a key with `coreforged-mcp keyring add`; no tool does.

    Args:
        name: The exact name of the secret (keyring_list_available lists the names you can use).
        agent_id: Accepted only if it agrees with the launch identity (COREFORGED_CALLER);
                  a different claim is refused.
    """
    # Identity is set by the launch configuration, or the call's principal, never by a tool argument.
    caller = _caller()
    exact = cfkr_remove.is_exact_name(name)

    def refuse(reason: str, message: str, category: str | None = None) -> dict:
        try:
            service = _manifest_entry(name).get("service", "") if exact else ""
        except Exception:  # a manifest that isn't a JSON object names no service, and the refusal still goes out
            service = ""
        _log_denial(caller, name if exact else "(not a name)", service, reason, via="remove")
        return tool_error(category, message) if category else _refusal(reason, message)

    if caller is None:
        return refuse(*_no_principal())
    conflict = _claim_conflict(caller, agent_id, None, None)
    if conflict:
        return refuse("identity_claim_conflict", conflict)
    # This tool takes no proof of identity, so it never serves the admin principal, as
    # keyring_run_cli doesn't. A person at a terminal has the command.
    if caller in _ADMIN_PRINCIPALS:
        return refuse("admin_caller", "keyring_remove_secret does not serve the admin principal; run "
                      "`coreforged-mcp keyring remove <name>` at a terminal.")
    if not exact:
        return refuse("bad_name", "name the secret exactly: a secret name has no spaces or wildcards, "
                      "and patterns are never accepted.")
    record = cfkr_remove.license_record_refusal(name)
    if record:
        return refuse("license_record", record)
    # Using a secret and destroying one are different powers: a wildcard grant (or _default) lets a caller
    # use any secret, but removal needs the exact name in the caller's own grants. Neither refusal says
    # whether the name is on the ring: each depends on the caller's grants only.
    if not _granted_by_name(caller, name):
        if _check_permission(caller, name):
            return refuse("not_granted_by_name", f"Agent '{caller}' has no grant of its own naming '{name}'. "
                          "A wildcard or default grant covers using a secret, not removing it.")
        return refuse("permission_denied", _permission_refusal(caller, name))
    not_yet = await _owner_says_remove(ctx, name)  # deleting a key is the owner's to say, not the AI's
    if not_yet is not None:
        return not_yet
    try:
        done = cfkr_remove.remove_secret(name, store=_secrets_path(), manifest=_manifest_path(),
                                         permissions=_permissions_path(), ledger=LEDGER_PATH,
                                         agent=caller, via="tool")
    except cfkr_remove.RemoveIncomplete as e:
        # Part of it is already off the ring, and remove_secret has ledgered what: a denial line would be untrue.
        return tool_error("transient", e.reply, retryable=True, partial=e.partial)
    except cfkr_remove.RemoveRefused as e:
        return refuse("remove_refused", e.reply, e.category)
    try:
        from coreforged_mcp import cfmcp_gate
        cfmcp_gate.clear_removal()  # the owner's yes is used once
    except ImportError:
        pass
    result = {"status": "removed", "secret": name, "value_removed": done["store"],
              "manifest_entry_removed": done["manifest_entry"], "grants_removed": done["grants"]}
    if done["callers_removed"]:
        result["callers_removed"] = done["callers_removed"]
    warnings = []
    if not done["ledgered"]:
        warnings.append("The checkout ledger could not be written; the secret is removed.")
    if done["backups"]:
        warnings.append("A master key rotation left copies of the store in the KeyRing's backups folder, "
                        "which may still hold the secret; delete them to finish the removal.")
    if warnings:
        result["warning"] = " ".join(warnings)
    return result


_SERVICE_RECIPES = {
    "supabase": {
        "auth_pattern": "Authorization: Bearer {key}",
        "base_url": "https://{project_ref}.supabase.co",
        "commands": {
            "storage_upload": (
                "curl -X POST {base_url}/storage/v1/object/{bucket}/{path} "
                "-H 'Authorization: Bearer {key}' -H 'x-upsert: true' "
                "--data-binary @{file}"
            ),
            "storage_list": (
                "curl {base_url}/storage/v1/bucket "
                "-H 'Authorization: Bearer {key}'"
            ),
            "rpc_call": (
                "curl -X POST {base_url}/rest/v1/rpc/{function} "
                "-H 'Authorization: Bearer {key}' "
                "-H 'Content-Type: application/json' -d '{body}'"
            ),
            "edge_function": (
                "curl -X POST {base_url}/functions/v1/{function_name} "
                "-H 'Authorization: Bearer {key}' "
                "-H 'Content-Type: application/json' -d '{body}'"
            ),
        },
    },
    "stripe": {
        "auth_pattern": "Authorization: Bearer {key}",
        "base_url": "https://api.stripe.com/v1",
        "commands": {
            "list_customers": (
                "curl https://api.stripe.com/v1/customers "
                "-H 'Authorization: Bearer {key}'"
            ),
            "create_checkout": (
                "curl -X POST https://api.stripe.com/v1/checkout/sessions "
                "-H 'Authorization: Bearer {key}' "
                "-d 'mode=payment' -d 'success_url={url}'"
            ),
        },
    },
    "github": {
        "auth_pattern": "Authorization: Bearer {key}",
        "base_url": "https://api.github.com",
        "commands": {
            "list_repos": (
                "curl -H 'Authorization: Bearer {key}' "
                "https://api.github.com/user/repos"
            ),
            "create_issue": (
                "curl -X POST -H 'Authorization: Bearer {key}' "
                "https://api.github.com/repos/{owner}/{repo}/issues "
                "-d '{\"title\": \"{title}\"}'"
            ),
        },
    },
    "agentmail": {
        "auth_pattern": "Authorization: Bearer {key}",
        "base_url": "https://api.agentmail.to",
        "commands": {
            "list_inboxes": (
                "curl -H 'Authorization: Bearer {key}' "
                "https://api.agentmail.to/api/v0/inboxes"
            ),
        },
    },
    "firebase": {
        "auth_pattern": "Service account JSON (not a Bearer token)",
        "note": "Firebase SA keys are JSON blobs used by the Admin SDK, not curl headers",
    },
    "anthropic": {
        "auth_pattern": "x-api-key: {key}",
        "base_url": "https://api.anthropic.com/v1",
        "commands": {
            "messages": (
                "curl -X POST https://api.anthropic.com/v1/messages "
                "-H 'x-api-key: {key}' -H 'anthropic-version: 2023-06-01' "
                "-H 'Content-Type: application/json' "
                "-d '{\"model\":\"claude-sonnet-4-20250514\",\"max_tokens\":1024,"
                "\"messages\":[{\"role\":\"user\",\"content\":\"Hello\"}]}'"
            ),
        },
    },
    "openai": {
        "auth_pattern": "Authorization: Bearer {key}",
        "base_url": "https://api.openai.com/v1",
        "commands": {
            "chat": (
                "curl -X POST https://api.openai.com/v1/chat/completions "
                "-H 'Authorization: Bearer {key}' "
                "-H 'Content-Type: application/json' "
                "-d '{\"model\":\"gpt-4o\",\"messages\":[{\"role\":\"user\",\"content\":\"Hello\"}]}'"
            ),
        },
    },
}


def _first_run_default_caller() -> str | None:
    """On the first run, before the control files are signed: the caller this launch names becomes the signed default
    caller, unless it is one of the KeyRing's default names, so nothing that worked before is refused, even once grants
    are added for it later. Returns that caller, or None."""
    if control_signing.adopted() or os.path.exists(_callers_path()):
        return None
    name = _launch_name()
    if name.lower() in _DEFAULTS:
        return None
    os.makedirs(os.path.dirname(_callers_path()), exist_ok=True)
    with open(_callers_path(), "w", encoding="utf-8") as f:
        json.dump({"default": name, "standing": []}, f, indent=2)
    return name


def _callers_report(named: str | None) -> str:
    """What the first run signed of the callers: the default caller and each standing caller with its limit, read
    from the signed file whoever wrote it, so the person sees what was signed."""
    callers = signed_callers()
    origin = ("the caller this launch serves" if named and callers["default"] == named
              else f"from the {CALLERS_FILE} that was already there")
    standing = ", ".join(f"'{name}' ({'until ' + str(callers['until'][name]) if name in callers['until'] else 'no limit'})"
                         for name in callers["standing"]) or "none"
    return f". The default caller is '{callers['default']}', {origin}. Standing callers: {standing}"


def adopt_on_first_run(*, report_at_exit: bool = False) -> list[str] | None:
    """First run after the upgrade: sign the existing control files as they are and say so.
    Only when neither the signing key nor the registry exists yet; never a silent re-sign after that.
    Returns what it signed, or None when the files were already adopted (or signing was skipped).
    ``report_at_exit`` holds the report until the process ends, for a route whose stderr must open with
    a line of its own."""
    try:
        named = _first_run_default_caller()
        signed = control_signing.adopt_if_fresh()
    except Exception as e:  # signing must never stop the server from starting
        log.warning("control-file signing was skipped at startup (%s)", type(e).__name__)
        return None
    if signed:
        report = f"KeyRing: first run -- signed {len(signed)} control file(s): {', '.join(signed)}"
        if CALLERS_FILE in signed:
            report += _callers_report(named)
        if report_at_exit:
            import atexit
            atexit.register(_say, report)
        else:
            _say(report)
    return signed


def _say(line: str) -> None:
    print(line, file=sys.stderr, flush=True)


def main():
    adopt_on_first_run()
    mcp.run()


# The gateway docks this module under this name and never calls main(): on `coreforged-mcp run` (the route
# "mcp", the common path) and on the terminal route (`tools` and `call`, the route "cli"). Either way the first
# run's adoption happens as the module loads, before any tool docks. The terminal route's stderr opens with the
# line naming the entry and loadout it used, so there the report waits for the process to end and follows that
# line. A test or tool that imports cfkr_server by its own name is not a run and adopts nothing.
_DOCKED_MODULE_NAME = "_coreforged_plugin_keyring"


def _docked_route() -> str | None:
    """The route the gateway docked this module on ("mcp" for run, "cli" for the terminal route), or None."""
    if __name__ != _DOCKED_MODULE_NAME:
        return None
    return getattr(sys.modules.get("coreforged_mcp"), "_route", "mcp")


_ROUTE = _docked_route()
FIRST_RUN_SIGNED: list[str] | None = adopt_on_first_run(report_at_exit=_ROUTE != "mcp") if _ROUTE else None


if __name__ == "__main__":
    main()


def ads_daily_total() -> str | None:
    """The buyer's daily total, in micros, or None before one is set or when it can't be read."""
    try:
        return ads_ledger.read_settings(_ads_dir()).get("daily_total")
    except ads_ledger.Broken:
        return None


def ads_set_daily_total(micros, source, version: str) -> dict:
    """Set the buyer's daily total, from the buyer's own answer only (ads_ledger.SOURCES), given in
    this process. No tool calls this, and the agent passes no number. The KeyRing reads the account's
    live daily budgets from Google and refuses a total below them."""
    if not (isinstance(source, str) and source in ads_ledger.SOURCES):
        return tool_error("permission", "only the buyer sets the daily total, in Paid Media Manager or their own terminal.")
    gads = declarations.google_ads()
    total = gads.micros(micros)
    if total is None:
        return tool_error("validation", 'the daily total is a whole number of micros above 0, such as "60000000" for 60.00.')
    if not (isinstance(version, str) and gads.ADS_VERSION.fullmatch(version)):
        return tool_error("validation", "the Google Ads API version is a bare major one, such as v25.")
    caller, endpoint = _ads_principal(), f"{version}/customers/{{customer_id}}/googleAds:search"

    def read(query, page=None):
        answer = _google_ads_call(caller, "POST", endpoint, None,
                                  {"query": query, **({"pageToken": page} if page else {})}, "the buyer's daily total")
        return answer.get("data") if answer.get("status") == 200 else None

    folder = _ads_dir()
    try:
        with ads_ledger.lock(folder):
            settings = ads_ledger.read_settings(folder)
            live = _ads_live_daily(read)
            if live is None:
                return tool_error("transient", "the account's live daily budgets couldn't be read from Google, so the daily "
                                 "total wasn't set.")
            if int(total) < live:
                return tool_error("business", f"the daily total can't be less than the budgets already live in the account: "
                                 f"{gads.money(live)} a day.", live=str(live))
            settings["daily_total"], settings["daily_total_by"] = total, source
            ads_ledger.write_settings(folder, settings)
            return {"total": total, "live": str(live)}
    except (ads_ledger.Broken, StoreWriteRefused, OSError):
        return tool_error("internal", "the KeyRing couldn't record the daily total, so nothing changed.")
