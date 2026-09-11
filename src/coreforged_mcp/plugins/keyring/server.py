"""KeyRing — sovereign secrets for AI agents.

Your API keys never appear in tool results, conversation context, or logs.
The keyring retrieves the secret, makes the authenticated API call, and returns
only the response data.

Works standalone:  python server.py
Works docked:     coreforged-mcp run  (auto-discovered via plugin.json)
"""

import json
import os
import sys
import logging
from datetime import date, timedelta

from mcp.server.fastmcp import FastMCP

_KEYRING_DIR = os.path.dirname(os.path.abspath(__file__))
if _KEYRING_DIR not in sys.path:
    sys.path.insert(0, _KEYRING_DIR)

from crypto import decrypt_store, migrate_to_encrypted, write_secrets
from allowlist import check_domain, KNOWN_SERVICE_DOMAINS
from agent_identity import resolve_caller
from notes import read_section, append_to_section, read_all as read_all_notes

logging.basicConfig(level=logging.INFO, format="%(name)s %(levelname)s %(message)s")
log = logging.getLogger("keyring")

_USER_KEYRING_DIR = os.path.join(os.path.expanduser("~"), ".coreforged", "keyring")


def _resolve_path(filename):
    """Check user keyring dir first, fall back to plugin dir."""
    user = os.path.join(_USER_KEYRING_DIR, filename)
    if os.path.exists(user):
        return user
    return os.path.join(_KEYRING_DIR, filename)


SECRETS_PATH = os.environ.get(
    "KEYRING_SECRET_STORE",
    _resolve_path(".secrets.json"),
)
MANIFEST_PATH = _resolve_path("secret_manifest.json")
PERMISSIONS_PATH = _resolve_path("permissions.json")
LEDGER_PATH = os.path.join(_USER_KEYRING_DIR, "checkout_ledger.jsonl")

mcp = FastMCP(
    "keyring",
    instructions=(
        "KeyRing — sovereign secrets for AI agents. "
        "API keys never appear in tool results. "
        "Use keyring_list_available to see accessible secrets, "
        "keyring_authenticated_request to make API calls with managed credentials."
    ),
)


def _load_json(path: str) -> dict:
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _load_secrets() -> dict:
    """Load secrets, handling both encrypted and plaintext formats."""
    if not os.path.exists(SECRETS_PATH):
        return {}
    migrate_to_encrypted(SECRETS_PATH)
    with open(SECRETS_PATH, encoding="utf-8") as f:
        return decrypt_store(f.read())


def _get_secret(name: str) -> str | None:
    """Read a secret value. DC-1: value used only for API calls, never returned."""
    secrets = _load_secrets()
    return secrets.get(name)


def _check_permission(caller_id: str, secret_name: str) -> bool:
    perms = _load_json(PERMISSIONS_PATH)
    allowed = perms.get(caller_id, perms.get("_default", []))
    return "*" in allowed or secret_name in allowed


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


def _log_checkout(agent_id: str, secret_name: str, service: str, purpose: str | None):
    import datetime
    entry = {
        "ts": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "agent": agent_id,
        "secret": secret_name,
        "service": service,
        "purpose": purpose,
    }
    try:
        with open(LEDGER_PATH, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry) + "\n")
    except OSError:
        log.warning("Failed to write checkout ledger")


def _log_denial(agent_id: str, secret_name: str, service: str, reason: str):
    import datetime
    entry = {
        "ts": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "status": "denied",
        "agent": agent_id,
        "secret": secret_name,
        "service": service,
        "reason": reason,
    }
    try:
        with open(LEDGER_PATH, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry) + "\n")
    except OSError:
        log.warning("Failed to write denial to checkout ledger")


@mcp.tool()
def keyring_list_available(agent_id: str | None = None) -> dict:
    """List secrets the calling agent can access. Returns names and descriptions — never values.

    Args:
        agent_id: Identifier for the calling agent (optional).
    """
    manifest = _load_json(MANIFEST_PATH)
    secrets = manifest.get("secrets", {})
    perms = _load_json(PERMISSIONS_PATH)

    caller = agent_id or "default"
    allowed = perms.get(caller, perms.get("_default", []))

    available = {}
    today = date.today()
    for name, info in secrets.items():
        if "*" in allowed or name in allowed:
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

    return {"agent": caller, "available_secrets": available, "count": len(available)}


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

    identity = _resolve_caller_identity(agent_id, did, agentmail_inbox)
    caller = identity.agent_id

    if not identity.is_verified:
        if caller == "_admin" or caller == "admin":
            _log_denial(caller, secret_name, service, "unverified_admin")
            return {"error": "Identity verification required for admin access. Provide did or agentmail_inbox."}

    if not _check_permission(caller, secret_name):
        _log_denial(caller, secret_name, service, "permission_denied")
        return {"error": f"Agent '{caller}' does not have permission to access '{secret_name}'."}

    secret = _get_secret(secret_name)
    if secret is None:
        _log_denial(caller, secret_name, service, "secret_not_found")
        return {"error": f"Secret '{secret_name}' not found in store."}

    _log_checkout(caller, secret_name, service, purpose)

    base_url = (params or {}).pop("base_url", None)
    auth_type = (params or {}).pop("auth_type", "bearer")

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

    if not base_url:
        base_url = KNOWN_BASES.get(service)
        if not base_url:
            return {
                "error": f"No base_url for service '{service}'. Pass base_url in params.",
            }

    domain_error = check_domain(base_url, service)
    if domain_error:
        return {"error": domain_error}

    url = f"{base_url}/{endpoint.lstrip('/')}" if endpoint else base_url
    if params:
        url += "?" + urllib.parse.urlencode(params)

    headers = {"Accept": "application/json", "Content-Type": "application/json"}

    if auth_type == "bearer":
        headers["Authorization"] = f"Bearer {secret}"
    elif auth_type == "basic":
        import base64
        encoded = base64.b64encode(f"{secret}:".encode()).decode()
        headers["Authorization"] = f"Basic {encoded}"
    elif auth_type == "header":
        header_name = (params or {}).pop("auth_header", "X-API-Key")
        headers[header_name] = secret

    data = json.dumps(body).encode("utf-8") if body else None
    req = urllib.request.Request(url, data=data, method=method, headers=headers)

    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            response_data = json.loads(resp.read().decode("utf-8"))
            return {"status": resp.status, "data": response_data}
    except urllib.error.HTTPError as e:
        body_text = e.read().decode("utf-8", errors="replace")[:500]
        return {"status": e.code, "error": body_text}
    except (urllib.error.URLError, TimeoutError) as e:
        return {"error": str(e)}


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
    manifest = _load_json(MANIFEST_PATH)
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
        return {"error": f"subsection must be one of: {', '.join(sorted(valid))}"}
    ok = append_to_section(service, subsection, text)
    if not ok:
        return {
            "error": f"No notes section for '{service}'. "
                     "Run `coreforged-mcp consolidate` to create it.",
        }
    return {"status": "appended", "service": service, "subsection": subsection}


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


def main():
    mcp.run()


if __name__ == "__main__":
    main()
