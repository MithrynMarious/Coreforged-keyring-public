"""Agent identity verification for KeyRing tool calls.

Verifies WHO is calling a KeyRing tool before granting access to secrets.
Distinct from customer identity (identity.py / shard system) which tracks
WHO BOUGHT the product.

Two verification methods:
  - DID (did:key) — checked against local registry
  - AgentMail — inbox ownership verified via API

Unverified callers get read-only access (list only, no secret access).
"""

import json
import os
import logging
from dataclasses import dataclass
from enum import Enum

log = logging.getLogger("keyring.agent_identity")

_REGISTRY_PATH = os.path.join(
    os.path.expanduser("~"), ".coreforged", "keyring", "did_registry.json"
)


class VerifyMethod(Enum):
    DID = "did:key"
    AGENTMAIL = "agentmail"
    LAUNCH = "launch"  # identity from the server's launch configuration (KEYRING-220 S-65)
    UNVERIFIED = "unverified"


@dataclass
class AgentIdentity:
    agent_id: str
    method: VerifyMethod
    display_name: str | None = None

    @property
    def is_verified(self) -> bool:
        return self.method != VerifyMethod.UNVERIFIED

    def to_dict(self) -> dict:
        return {
            "agent_id": self.agent_id,
            "method": self.method.value,
            "verified": self.is_verified,
            "display_name": self.display_name,
        }


def _verify_did(did_string: str) -> AgentIdentity | None:
    """Verify agent identity via DID against local registry."""
    if not did_string.startswith("did:key:"):
        log.error("Invalid DID format: %s", did_string)
        return None

    if os.path.exists(_REGISTRY_PATH):
        try:
            with open(_REGISTRY_PATH, encoding="utf-8") as f:
                registry = json.load(f)
        except (json.JSONDecodeError, OSError):
            registry = {}

        entry = registry.get(did_string)
        if entry and not entry.get("revoked", False):
            return AgentIdentity(
                agent_id=did_string,
                method=VerifyMethod.DID,
                display_name=entry.get("name"),
            )
        elif entry and entry.get("revoked"):
            log.warning("DID %s is revoked", did_string)
            return None

    log.info("DID %s format-valid but no registry entry", did_string)
    return None


def _verify_agentmail(bearer_token: str, claimed_inbox: str) -> AgentIdentity | None:
    """Verify agent identity via AgentMail inbox ownership."""
    import urllib.request
    import urllib.error
    from cfkr_safe_http import safe_urlopen  # no-follow: the AM token never chases a redirect (S-65 r2)

    url = "https://api.agentmail.to/inboxes"
    req = urllib.request.Request(url, headers={
        "Authorization": f"Bearer {bearer_token}",
        "Accept": "application/json",
    })

    try:
        with safe_urlopen(req, timeout=10) as resp:
            if 300 <= resp.status < 400:
                log.error("AgentMail verification got a redirect; not followed")
                return None
            data = json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError) as e:
        log.error("AgentMail verification failed: %s", e)
        return None

    inboxes = data.get("inboxes", data if isinstance(data, list) else [])
    for inbox in inboxes:
        addr = inbox.get("address", inbox.get("email", ""))
        if addr.lower() == claimed_inbox.lower():
            return AgentIdentity(
                agent_id=addr,
                method=VerifyMethod.AGENTMAIL,
                display_name=claimed_inbox.split("@")[0],
            )

    log.warning("Claimed inbox %s not found in AgentMail response", claimed_inbox)
    return None


def resolve_caller(
    agent_id: str | None = None,
    did: str | None = None,
    agentmail_token: str | None = None,
    agentmail_inbox: str | None = None,
    keyring_secrets: dict | None = None,
) -> AgentIdentity:
    """Resolve the calling agent's identity. DID preferred.

    The S-28 self-bootstrap was removed (KEYRING-220 S-65 r2): it verified a
    claimed inbox with the keyring's own AgentMail key, so a bare claim proved
    nothing. ``keyring_secrets`` is accepted and ignored for call-site
    compatibility; identity now comes from a real DID or a caller-supplied token,
    or from the server's launch configuration, never from a bare claim.
    """
    _ = keyring_secrets  # deliberately unused; self-bootstrap removed (S-65 r2)
    if did:
        result = _verify_did(did)
        if result:
            return result

    if agentmail_token and agentmail_inbox:
        result = _verify_agentmail(agentmail_token, agentmail_inbox)
        if result:
            return result

    return AgentIdentity(
        agent_id=agent_id or "unknown",
        method=VerifyMethod.UNVERIFIED,
    )
