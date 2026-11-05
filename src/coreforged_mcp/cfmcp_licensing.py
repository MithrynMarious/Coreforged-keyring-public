"""License validation via Polar's unauthenticated API.

No API token is needed in the distributed product. Polar generates
license keys on purchase; we validate them here. Cached results allow offline
grace periods.
"""

import json
import logging
import os
import time
import urllib.request
import urllib.error
from coreforged_mcp.cfmcp_errors import tool_error  # one shape for every failure

log = logging.getLogger("coreforged.licensing")

POLAR_VALIDATE_URL = "https://api.polar.sh/v1/customer-portal/license-keys/validate"
POLAR_ACTIVATE_URL = "https://api.polar.sh/v1/customer-portal/license-keys/activate"
POLAR_DEACTIVATE_URL = "https://api.polar.sh/v1/customer-portal/license-keys/deactivate"

_CACHE_DIR = os.path.join(os.path.expanduser("~"), ".coreforged", "licenses")
_CACHE_TTL = 24 * 60 * 60  # 24 hours
_GRACE_TTL = 72 * 60 * 60  # 72 hours offline grace


def _cache_path(plugin_name: str) -> str:
    return os.path.join(_CACHE_DIR, f"{plugin_name}.json")


def _read_cache(plugin_name: str) -> dict | None:
    path = _cache_path(plugin_name)
    if not os.path.isfile(path):
        return None
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return data
    except (json.JSONDecodeError, OSError):
        return None


def _write_cache(plugin_name: str, result: dict) -> bool:
    """Save ``result`` as ``plugin_name``'s record: True when it was saved."""
    result["_cached_at"] = time.time()
    try:
        os.makedirs(_CACHE_DIR, exist_ok=True)
        with open(_cache_path(plugin_name), "w", encoding="utf-8") as f:
            json.dump(result, f, indent=2)
        return True
    except OSError as e:
        log.warning("Failed to cache license for %s: %s", plugin_name, type(e).__name__)
        return False


def _forget(plugin_name: str) -> None:
    """Remove ``plugin_name``'s record, if there is one."""
    try:
        os.remove(_cache_path(plugin_name))
    except OSError:
        pass


def _polar_post(url: str, body: dict) -> dict:
    """POST to Polar API. No auth token — these endpoints are public."""
    data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(
        url, data=data, method="POST",
        headers={"Content-Type": "application/json", "Accept": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        return json.loads(resp.read().decode("utf-8"))


# DRAFT wording, waiting for approval.
_KEY_REFUSED = "DRAFT: The licensing server didn't accept the key."
_UNREACHABLE = "DRAFT: The licensing server could not be reached ({fault})."
_SERVER_FAILED = "DRAFT: The licensing server couldn't check the key (HTTP {code})."
_NOT_ACTIVATED = "DRAFT: The licensing server didn't activate the key (HTTP {code})."
_ACTIVATION_ASK = ("DRAFT: Activating {name} uses one of this key's activations, so nothing was activated. To "
                   "activate it on this computer, run coreforged-mcp install-plugin in your own terminal and type "
                   "yes when it asks.")
_ACTIVATION_UNKNOWN = ("DRAFT: {name}'s last activation never confirmed, so nothing more was activated, to keep "
                       "from using a second one. Activating again may use another: to do it, run coreforged-mcp "
                       "install-plugin in your own terminal and type yes.")
_ACTIVATION_NOT_SAVED = ("DRAFT: {name} couldn't save a record of its activation on this computer, so nothing was "
                         "activated. Check that your home folder can be written to, then try again.")
_ACTIVATION_PROMPT = "DRAFT: Activating {name} uses one of this key's activations. Type yes to activate it here: "


def _answer_category(status: int) -> str:
    """The category of the licensing server's error answer: a busy or failing server is transient."""
    return "transient" if status == 429 or status >= 500 else "validation"


def validate_key(key: str, organization_id: str | None = None) -> dict:
    """Validate a license key against Polar.

    Returns dict with 'valid' bool, 'status', and license metadata.
    """
    body: dict = {"key": key}
    if organization_id:
        body["organization_id"] = organization_id

    try:
        resp = _polar_post(POLAR_VALIDATE_URL, body)
        return {
            "valid": True,
            "status": resp.get("status", "unknown"),
            "customer_id": resp.get("customer_id"),
            "product_id": resp.get("benefit", {}).get("product_id"),
            "usage": resp.get("usage", 0),
            "limit": resp.get("limit"),
            "expires_at": resp.get("expires_at"),
        }
    except urllib.error.HTTPError as e:
        if e.code == 404 or e.code == 422:
            return tool_error("validation", _KEY_REFUSED, valid=False, status="invalid")
        return tool_error(_answer_category(e.code), _SERVER_FAILED.format(code=e.code), valid=False, status="api_error")
    except (urllib.error.URLError, TimeoutError) as e:
        return tool_error("transient", _UNREACHABLE.format(fault=type(e).__name__), valid=False, status="unreachable")


def activate_key(key: str, label: str, organization_id: str | None = None) -> dict:
    """Activate a license key on this machine.

    Label should identify the machine (e.g., hostname or a generated ID).
    """
    body: dict = {"key": key, "label": label}
    if organization_id:
        body["organization_id"] = organization_id

    try:
        resp = _polar_post(POLAR_ACTIVATE_URL, body)
        return {
            "activated": True,
            "activation_id": resp.get("id"),
        }
    except urllib.error.HTTPError as e:
        return tool_error(_answer_category(e.code), _NOT_ACTIVATED.format(code=e.code), retryable=False,
                          activated=False)
    except (urllib.error.URLError, TimeoutError) as e:
        return tool_error("transient", _UNREACHABLE.format(fault=type(e).__name__), retryable=False, activated=False)


def activate_once(plugin_name: str, key: str, organization_id: str | None = None, *, yes: bool = False) -> dict:
    """Activate ``plugin_name``'s key on this install at most once, and only on the buyer's own ``yes``.

    Its "activation" is "active" when this install's activation is on record; "waiting" when none is, and nothing
    was spent; "unconfirmed" when one was asked for but its answer never came, so nobody here knows whether it was
    spent; "not_saved" when the record that must come first couldn't be saved, so none was asked for; and "refused"
    when the licensing server refused it. A pending record is saved before the activate call, so a lost reply, or a
    record that can't be saved afterwards, never leads to a second activation on its own."""
    record_name = f"{plugin_name}_activation"
    record = _read_cache(record_name) or {}
    if record.get("activated"):
        return {"activation": "active"}
    if not yes:
        if record.get("pending"):
            return {"activation": "unconfirmed", "message": _ACTIVATION_UNKNOWN.format(name=plugin_name)}
        return {"activation": "waiting", "message": _ACTIVATION_ASK.format(name=plugin_name)}
    if not _write_cache(record_name, {"pending": True}):
        return {"activation": "not_saved", "message": _ACTIVATION_NOT_SAVED.format(name=plugin_name)}
    act = activate_key(key, _machine_label(), organization_id)
    if act.get("activated"):
        _write_cache(record_name, act)  # if this can't be saved, the pending record stays, and nothing spends again
        return {"activation": "active"}
    if act.get("errorCategory") != "validation":  # no answer, or a failing server: one may have been spent
        return {"activation": "unconfirmed", "message": _ACTIVATION_UNKNOWN.format(name=plugin_name)}
    _forget(record_name)  # the server refused it, so none was spent
    return {**act, "activation": "refused"}


def _machine_label() -> str:
    """Generate a stable machine identifier for activation tracking."""
    import platform
    import hashlib
    raw = f"{platform.node()}-{platform.system()}-{platform.machine()}"
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


def check_plugin_license(
    plugin_name: str,
    manifest: dict,
    *,
    force_revalidate: bool = False,
) -> dict:
    """Check if a plugin's license is valid.

    Uses cached validation when available and fresh. Falls back to cache during
    network failures (grace period). Free/bundled plugins always pass.

    Returns: {"allowed": bool, "reason": str, ...}
    """
    if not manifest.get("license_required", False):
        return {"allowed": True, "reason": "free_plugin"}

    key = manifest.get("license_key")
    if not key:
        return {
            "allowed": False,
            "reason": "no_key",
            "message": (
                f"Plugin '{plugin_name}' requires a license key. "
                f"Install with: coreforged-mcp install-plugin <zip> --key YOUR_KEY"
            ),
        }

    if not force_revalidate:
        cached = _read_cache(plugin_name)
        if cached:
            age = time.time() - cached.get("_cached_at", 0)
            if age < _CACHE_TTL and cached.get("valid"):
                return {"allowed": True, "reason": "cached_valid", "age_hours": round(age / 3600, 1)}

    result = validate_key(key, manifest.get("organization_id"))

    if result["valid"]:
        _write_cache(plugin_name, result)

        activation = activate_once(plugin_name, key, manifest.get("organization_id"))  # it never spends one here
        if activation.get("message"):
            log.warning("%s", activation["message"])
        return {"allowed": True, "reason": "validated", "status": result.get("status"), **activation}

    if result["status"] == "unreachable":
        cached = _read_cache(plugin_name)
        if cached and cached.get("valid"):
            age = time.time() - cached.get("_cached_at", 0)
            if age < _GRACE_TTL:
                return {
                    "allowed": True,
                    "reason": "offline_grace",
                    "age_hours": round(age / 3600, 1),
                    "message": "Polar API unreachable — using cached validation.",
                }
        return {
            "allowed": False,
            "reason": "unreachable_no_cache",
            "message": (
                f"Cannot validate license for '{plugin_name}' — Polar API unreachable "
                f"and no cached validation available."
            ),
        }

    return {
        "allowed": False,
        "reason": "invalid_key",
        "message": f"License key for '{plugin_name}' is not valid: {result.get('status')}",
    }
