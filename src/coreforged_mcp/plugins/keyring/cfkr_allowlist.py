"""Domain allowlist for KeyRing authenticated requests.

Prevents secret exfiltration by restricting which domains can receive
credentials via keyring_authenticated_request. Known service adapters
bypass the check (their base URLs are hardcoded). Custom/generic
requests must target an explicitly allowed domain.
"""

import json
import ipaddress
import logging
import os
from urllib.parse import urlparse

log = logging.getLogger("keyring.allowlist")

_ALLOWLIST_FILE = os.path.join(
    os.path.expanduser("~"), ".coreforged", "keyring", "allowed_domains.json"
)

KNOWN_SERVICE_DOMAINS = {
    "github": "api.github.com",
    "stripe": "api.stripe.com",
    "openai": "api.openai.com",
    "anthropic": "api.anthropic.com",
    "supabase": "supabase.co",
    "google": "googleapis.com",
    "ga4": "analyticsdata.googleapis.com",
    "search-console": "searchconsole.googleapis.com",
    "pagespeed": "pagespeedonline.googleapis.com",
    "firebase": "firebase.googleapis.com",
    "slack": "slack.com",
    "discord": "discord.com",
    "huggingface": "huggingface.co",
    "aws": "amazonaws.com",
    "azure": "azure.com",
    "cloudflare": "api.cloudflare.com",
    "twilio": "api.twilio.com",
    "sendgrid": "api.sendgrid.com",
    "loops": "app.loops.so",
    "resend": "api.resend.com",
    "polar": "api.polar.sh",
    "agentmail": "api.agentmail.to",
    "linear": "api.linear.app",
    "vercel": "api.vercel.com",
    "netlify": "api.netlify.com",
    "sentry": "sentry.io",
    "datadog": "api.datadoghq.com",
}


def _load_user_allowlist() -> list[str]:
    if not os.path.isfile(_ALLOWLIST_FILE):
        return []
    try:
        with open(_ALLOWLIST_FILE, encoding="utf-8") as f:
            data = json.load(f)
        return data.get("domains", [])
    except (json.JSONDecodeError, OSError):
        return []


def _save_user_allowlist(domains: list[str]):
    d = os.path.dirname(_ALLOWLIST_FILE)
    if d and not os.path.isdir(d):
        os.makedirs(d, exist_ok=True)
    with open(_ALLOWLIST_FILE, "w", encoding="utf-8") as f:
        json.dump({"domains": sorted(set(domains))}, f, indent=2)


def _is_private_ip(hostname: str) -> bool:
    """Check if a hostname resolves to a private/loopback IP (SSRF prevention)."""
    if hostname in ("localhost", "127.0.0.1", "::1", "0.0.0.0"):
        return True
    try:
        addr = ipaddress.ip_address(hostname)
        return addr.is_private or addr.is_loopback or addr.is_reserved
    except ValueError:
        return False


def _domain_matches(hostname: str, allowed: str) -> bool:
    """Check if hostname matches an allowed domain pattern.

    Supports exact match and wildcard subdomains:
    - "api.github.com" matches "api.github.com"
    - "*.example.com" matches "api.example.com" and "sub.api.example.com"
    - "github.com" matches "api.github.com" (suffix match for known domains)
    """
    hostname = hostname.lower().rstrip(".")
    allowed = allowed.lower().rstrip(".")

    if hostname == allowed:
        return True

    if allowed.startswith("*."):
        suffix = allowed[2:]
        return hostname == suffix or hostname.endswith("." + suffix)

    return hostname.endswith("." + allowed)


def check_domain(base_url: str, service: str | None = None) -> str | None:
    """Validate a base_url against the allowlist.

    Returns None if allowed, or an error message string if blocked.
    Registered service adapters with hardcoded base URLs bypass this check.
    """
    try:
        parsed = urlparse(base_url)
        hostname = parsed.hostname or ""
    except Exception:
        return f"Invalid URL: {base_url}"

    if not hostname:
        return f"No hostname in URL: {base_url}"

    if _is_private_ip(hostname):
        return (
            f"Private/internal addresses are blocked for security (SSRF prevention): {hostname}. "
            f"This is not configurable."
        )

    all_known = set(KNOWN_SERVICE_DOMAINS.values())
    for known in all_known:
        if _domain_matches(hostname, known):
            return None

    user_domains = _load_user_allowlist()
    for allowed in user_domains:
        if _domain_matches(hostname, allowed):
            return None

    try:  # the host came in a URL the AI supplied: it goes into a command only as a plain word
        from cfkr_held_names import plain_word
    except ImportError:  # run beside a KeyRing that predates the check: no command is given
        def plain_word(value):
            return False
    if not plain_word(hostname):
        return (
            f"Domain '{hostname}' is not in the allowlist, and its name isn't plain letters, digits, dots and dashes, so no "
            "command is given for it. Ask the owner to check the address."
        )
    return (
        f"Domain '{hostname}' is not in the allowlist. "
        f"Add it with: coreforged-mcp allow-domain {hostname}"
    )


def add_domain(domain: str) -> str:
    """Add a domain to the user's allowlist. Returns confirmation message."""
    domain = domain.lower().strip().rstrip(".")
    if _is_private_ip(domain):
        return f"Cannot allow private/internal address: {domain}"

    domains = _load_user_allowlist()
    if domain in domains:
        return f"Domain '{domain}' is already in the allowlist."

    domains.append(domain)
    _save_user_allowlist(domains)
    log.info("Added %s to domain allowlist", domain)
    return f"Added '{domain}' to the allowlist."


def remove_domain(domain: str) -> str:
    """Remove a domain from the user's allowlist."""
    domain = domain.lower().strip().rstrip(".")
    domains = _load_user_allowlist()
    if domain not in domains:
        return f"Domain '{domain}' is not in the allowlist."

    domains.remove(domain)
    _save_user_allowlist(domains)
    return f"Removed '{domain}' from the allowlist."


def list_domains() -> dict:
    """List all allowed domains (known + user-added)."""
    return {
        "known_services": KNOWN_SERVICE_DOMAINS,
        "user_added": _load_user_allowlist(),
    }
