"""Identity shard intake and verification.

Bridges 'I activated on the website' to 'my CLI knows I'm a verified customer.'
The shard is a SHA-256 hash of license_key + email + product_slug, generated
during activation and verified against a Supabase Edge Function.
"""

import json
import os
import urllib.request
import urllib.error


COREFORGED_DIR = os.path.join(os.path.expanduser("~"), ".coreforged")
IDENTITY_FILE = os.path.join(COREFORGED_DIR, "identity.json")

VERIFY_ENDPOINT = "https://kpczqsotqrfbkzmsgjnn.supabase.co/functions/v1/verify-shard"


def load_identity() -> dict | None:
    """Load cached identity from disk. Returns None if unclaimed."""
    if not os.path.isfile(IDENTITY_FILE):
        return None
    try:
        with open(IDENTITY_FILE, encoding="utf-8") as f:
            data = json.load(f)
        if data.get("shard") and data.get("product"):
            return data
        return None
    except (json.JSONDecodeError, OSError):
        return None


def verify_shard(shard: str, timeout: float = 15.0) -> dict:
    """Verify a shard against the remote endpoint.

    Returns the response dict on success. Raises ValueError with a
    human-readable message on failure.
    """
    payload = json.dumps({"shard": shard}).encode("utf-8")
    req = urllib.request.Request(
        VERIFY_ENDPOINT,
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )

    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        if e.code == 404:
            try:
                body = json.loads(e.read().decode("utf-8"))
                err = body.get("error", "shard_not_found")
            except Exception:
                err = "shard_not_found"
            raise ValueError(f"This shard is not recognized ({err}).")
        raise ValueError(f"Verification failed (HTTP {e.code}).")
    except urllib.error.URLError as e:
        raise ValueError(f"Could not reach verification server: {e.reason}")
    except Exception as e:
        raise ValueError(f"Verification failed: {e}")

    if not body.get("valid"):
        raise ValueError(
            body.get("error", "This shard is not recognized.")
        )

    return body


def claim(shard: str) -> dict:
    """Verify and store an identity shard.

    Returns the identity dict that was stored.
    Raises ValueError if the shard is invalid.
    """
    result = verify_shard(shard)

    identity = {
        "shard": shard,
        "product": result.get("product", "unknown"),
        "email_masked": result.get("email_masked", ""),
        "activated_at": result.get("activated_at", ""),
        "capabilities": result.get("capabilities", []),
    }

    os.makedirs(COREFORGED_DIR, exist_ok=True)
    with open(IDENTITY_FILE, "w", encoding="utf-8") as f:
        json.dump(identity, f, indent=2)

    return identity


def unclaim() -> bool:
    """Remove identity (factory reset). Returns True if identity existed."""
    if os.path.isfile(IDENTITY_FILE):
        os.remove(IDENTITY_FILE)
        return True
    return False


def format_identity_line(identity: dict | None) -> str:
    """One-line identity summary for status display."""
    if identity is None:
        return "Not registered (run 'coreforged-mcp claim <shard>' to register)"
    email = identity.get("email_masked", "unknown")
    product = identity.get("product", "unknown").title()
    return f"Registered to: {email} — {product}"
