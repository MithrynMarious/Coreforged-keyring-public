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
            return {"error": "Identity verification required for admin access. Provide did or agentmail_inbox."}

    if not _check_permission(caller, secret_name):
        return {"error": f"Agent '{caller}' does not have permission to access '{secret_name}'."}

    secret = _get_secret(secret_name)
    if secret is None:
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


def main():
    mcp.run()


if __name__ == "__main__":
    main()
