"""License validation via Polar's unauthenticated API.

No API token is needed in the distributed product. Polar generates
license keys on purchase; we validate them here. Cached results allow offline
grace periods.
"""

import contextlib
import hashlib
import json
import logging
import os
import re
import subprocess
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


_RECORD_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
_UNNAMED_PRODUCT = "this product"  # DRAFT: the word a line shows for a product whose name isn't a plain name


def _shown_name(plugin_name) -> str:
    """The product's name as a line shown to the buyer gives it: the manifest's name when it's a plain plugin name
    of 64 characters at most, else a fixed word, so a zip's own name can't word the gateway's lines or its
    prompts, a newline and a request for some other secret included."""
    if (isinstance(plugin_name, str) and len(plugin_name) <= 64 and _RECORD_NAME.fullmatch(plugin_name)
            and ".." not in plugin_name):
        return plugin_name
    return _UNNAMED_PRODUCT


def _said(template: str, plugin_name) -> str:
    """``template`` with the product's shown name (_shown_name), and the fixed word given a capital where it opens
    the line."""
    line = template.format(name=_shown_name(plugin_name))
    return line.replace("DRAFT: " + _UNNAMED_PRODUCT, "DRAFT: " + _UNNAMED_PRODUCT.capitalize(), 1)


def _said_quoted(template: str, plugin_name, **values) -> str:
    """``template``, which quotes the product's name, as the buyer sees it: a plain name in its quotes, and
    otherwise the fixed word with no quotes and no "plugin" before it, so the line reads as a sentence, such as
    "This product requires a license key." ``values`` fill the template's other fields."""
    if _shown_name(plugin_name) == plugin_name:
        return template.format(name=plugin_name, **values)
    for quoted in ("Plugin '{name}'", "plugin '{name}'", "'{name}'"):
        template = template.replace(quoted, "{name}")
    line = template.format(name=_UNNAMED_PRODUCT, **values)
    return line[:1].upper() + line[1:] if line.startswith(_UNNAMED_PRODUCT) else line


def _cache_path(plugin_name: str) -> str | None:
    """Where ``plugin_name``'s record lives in the licenses folder, or None for a name with path parts, which would
    put the record somewhere else."""
    if not isinstance(plugin_name, str) or not _RECORD_NAME.fullmatch(plugin_name) or ".." in plugin_name:
        return None
    return os.path.join(_CACHE_DIR, f"{plugin_name}.json")


def _read_cache(plugin_name: str) -> dict | None:
    path = _cache_path(plugin_name)
    if not path or not os.path.isfile(path):
        return None
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return data
    except (json.JSONDecodeError, OSError):
        return None


def _current_user_sid() -> str | None:
    """The SID of the account this process runs as, read from its own token (Windows), or None when it can't be read.
    Unlike the USERNAME variable, which anyone can set to any name, it can't name another account."""
    import ctypes
    from ctypes import wintypes
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    advapi32.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
    advapi32.OpenProcessToken.restype = wintypes.BOOL
    advapi32.GetTokenInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
                                             ctypes.POINTER(wintypes.DWORD)]
    advapi32.GetTokenInformation.restype = wintypes.BOOL
    advapi32.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.LPWSTR)]
    advapi32.ConvertSidToStringSidW.restype = wintypes.BOOL
    token = wintypes.HANDLE()
    if not advapi32.OpenProcessToken(kernel32.GetCurrentProcess(), 0x0008, ctypes.byref(token)):  # TOKEN_QUERY
        return None
    try:
        size = wintypes.DWORD()
        advapi32.GetTokenInformation(token, 1, None, 0, ctypes.byref(size))  # TokenUser: how big it is
        buffer = ctypes.create_string_buffer(size.value)
        if not size.value or not advapi32.GetTokenInformation(token, 1, buffer, size, ctypes.byref(size)):
            return None
        sid = ctypes.cast(buffer, ctypes.POINTER(ctypes.c_void_p))[0]  # TOKEN_USER starts with the user's SID
        text = wintypes.LPWSTR()
        if not advapi32.ConvertSidToStringSidW(sid, ctypes.byref(text)):
            return None
        try:
            return text.value
        finally:
            kernel32.LocalFree(ctypes.cast(text, ctypes.c_void_p))
    finally:
        kernel32.CloseHandle(token)


def _owner_only(path: str) -> bool:
    """Make ``path`` readable and writable by its owner alone: 0o600 on POSIX, and on Windows an access list that
    holds only the account this process runs as, named by its SID, with nothing inherited from its folder. True when
    that holds."""
    if os.name != "nt":
        os.chmod(path, 0o600)
        return True
    try:
        sid = _current_user_sid()
    except (OSError, AttributeError, ValueError):
        return False
    if not sid or not re.fullmatch(r"S-1(-\d+)+", sid):
        return False
    done = subprocess.run(["icacls", path, "/inheritance:r", "/grant:r", f"*{sid}:(F)"], capture_output=True,
                          timeout=10)
    return done.returncode == 0


def _write_cache(plugin_name: str, result: dict) -> bool:
    """Save ``result`` as ``plugin_name``'s record, whole or not at all: True when it was saved. It goes to a temp
    file made new and owner-only, which then replaces the record, so a full disk or a crash leaves the old record as
    it was, and a link planted at the record's path is replaced, never written through."""
    path = _cache_path(plugin_name)
    if path is None:
        return False
    result["_cached_at"] = time.time()
    temporary = path + ".tmp"
    try:
        os.makedirs(_CACHE_DIR, exist_ok=True)
        with contextlib.suppress(FileNotFoundError):
            os.remove(temporary)  # one a crash left
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
        try:
            with open(fd, "w", encoding="utf-8") as f:
                json.dump(result, f, indent=2)
                f.flush()
                os.fsync(f.fileno())
            if not _owner_only(temporary):
                raise OSError("the record couldn't be made owner-only")
            os.replace(temporary, path)
        except BaseException:
            with contextlib.suppress(OSError):
                os.remove(temporary)
            raise
        return True
    except (OSError, subprocess.SubprocessError) as e:
        log.warning("Failed to cache license for %s: %s", plugin_name, type(e).__name__)
        return False


def _forget(plugin_name: str) -> None:
    """Remove ``plugin_name``'s record, if there is one."""
    path = _cache_path(plugin_name)
    if path:
        with contextlib.suppress(OSError):
            os.remove(path)


def _take_turn(plugin_name: str) -> int | None:
    """Take ``plugin_name``'s activation lock without waiting: its file descriptor, -1 when another call holds it, or
    None when it can't be made. The system lets it go when the process ends, so a crash never leaves it held."""
    path = _cache_path(plugin_name)
    if path is None:
        return None
    try:
        os.makedirs(_CACHE_DIR, exist_ok=True)
        fd = os.open(path + ".lock", os.O_RDWR | os.O_CREAT | getattr(os, "O_BINARY", 0), 0o600)
    except OSError:
        return None
    try:
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(fd)
        return -1
    return fd


def _end_turn(fd: int) -> None:
    """Let _take_turn's lock go."""
    try:
        if os.name == "nt":
            import msvcrt
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(fd, fcntl.LOCK_UN)
    except OSError:
        pass
    finally:
        os.close(fd)


def _key_mark(key: str) -> str:
    """The fingerprint an activation record names its key by: the first 32 hex digits of SHA-256 over a fixed label
    and the key. A one-way hash of a long random key, cut short, so the record names the key without holding it."""
    return hashlib.sha256(b"coreforged-mcp activation record\0" + key.encode("utf-8")).hexdigest()[:32]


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
_ACTIVATION_ASK = ("DRAFT: {name} isn't activated on this computer yet. Activating uses one of this key's "
                   "activations, so it waits for your own yes. To activate it, run coreforged-mcp install-plugin "
                   "<the product's zip> in your own terminal (on Windows, PowerShell or Command Prompt). It asks for "
                   "your key, and then for your yes.")
_ACTIVATION_UNKNOWN = ("DRAFT: {name}'s last activation was asked for, but this computer has no record that it went "
                       "through, so nothing more was activated, to keep from using a second one. Activating again "
                       "may use another: to do it, run coreforged-mcp install-plugin <the product's zip> in your own "
                       "terminal (on Windows, PowerShell or Command Prompt). It asks for your key, and then for your "
                       "yes.")
_ACTIVATION_NOT_RECORDED = ("DRAFT: {name} was activated, but this computer couldn't save the record that says so, "
                            "or couldn't make it private to your account, so nothing more will be activated on its "
                            "own. Check that your home folder can be written to and that your account can change who "
                            "may open its files.")
_ACTIVATION_NOT_SAVED = ("DRAFT: {name} couldn't save a record of its activation on this computer, or couldn't make "
                         "it private to your account, so nothing was activated. Check that your home folder can be "
                         "written to and that your account can change who may open its files, then try again.")
_ACTIVATION_PROMPT = "DRAFT: Activating {name} uses one of this key's activations. Type yes to activate it here: "
_KEY_PROMPT = "DRAFT: {name} needs its license key. Type or paste it here; it won't show as you type: "
_KEY_PROMPT_SHOWN = "DRAFT: {name} needs its license key. Type or paste it here: "  # the buyer chose to see it
_NEEDS_KEY = "Plugin '{name}' requires a license key. "
_CANT_CHECK = "Cannot validate license for '{name}' — Polar API unreachable and no cached validation available."
_NOT_VALID = "License key for '{name}' is not valid: {status}"
_ADD_KEY = ("DRAFT: To add it, run coreforged-mcp install-plugin <the product's zip> in your own terminal (on "
            "Windows, PowerShell or Command Prompt), and type your key when it asks.")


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


def _this_keys(record: dict | None, mark: str) -> dict:
    """``record`` when it's for the key with fingerprint ``mark``, else an empty one. A record from before records
    named their key counts as this key's, so it never leads to a second activation."""
    record = record or {}
    return record if record.get("key", mark) == mark else {}


_FINGERPRINT = re.compile(r"[0-9a-f]{32}")


def _record_for(plugin_name: str, mark: str) -> dict:
    """This install's activation record for the key with fingerprint ``mark``: the install's own record when it's
    that key's, else the one kept for that key when another key's spend took its place, else an empty one."""
    own = _this_keys(_read_cache(f"{plugin_name}_activation"), mark)
    return own or _this_keys(_read_cache(f"{plugin_name}_activation-{mark}"), mark)


def _keep_aside(plugin_name: str, mark: str) -> bool:
    """Before a spend for the key with fingerprint ``mark`` takes this install's record, keep another key's activated
    or pending record as that key's own, so changing back to that key finds it. True when there's nothing to keep,
    or it was kept. A record whose key isn't a fingerprint is never used to name a file."""
    record = _read_cache(f"{plugin_name}_activation") or {}
    other = record.get("key")
    if not (isinstance(other, str) and _FINGERPRINT.fullmatch(other)) or other == mark:
        return True
    if not (record.get("activated") or record.get("pending")):
        return True
    return _write_cache(f"{plugin_name}_activation-{other}", dict(record))


def _activation_state(record: dict, plugin_name: str) -> dict:
    """What ``record`` says of this install's activation, with a sentence for the buyer when it isn't active."""
    if record.get("activated"):
        return {"activation": "active"}
    if record.get("pending"):
        return {"activation": "unconfirmed", "message": _said(_ACTIVATION_UNKNOWN, plugin_name)}
    return {"activation": "waiting", "message": _said(_ACTIVATION_ASK, plugin_name)}


def activate_once(plugin_name: str, key: str, organization_id: str | None = None, *, yes: bool = False) -> dict:
    """Activate ``plugin_name``'s key on this install at most once, and only on the buyer's own ``yes``.

    Its "activation" is "active" when this install's activation for this key is on record; "waiting" when none is,
    and nothing was spent; "unconfirmed" when one was asked for but its answer never came, or another install is
    asking now, so nobody here knows whether it was spent; "not_saved" when the record that must come first couldn't
    be saved, so none was asked for; "not_recorded" when one was spent but its record couldn't be saved, so the
    pending record stays; and "refused" when the licensing server refused it. The spend runs under the install's own
    lock, and a pending record is saved before the activate call, so no second activation follows on its own."""
    record_name = f"{plugin_name}_activation"
    mark = _key_mark(key)
    state = _activation_state(_record_for(plugin_name, mark), plugin_name)
    if state["activation"] == "active" or not yes:
        return state
    turn = _take_turn(record_name)
    if turn is None:
        return {"activation": "not_saved", "message": _said(_ACTIVATION_NOT_SAVED, plugin_name)}
    if turn == -1:  # another install is activating it now
        return {"activation": "unconfirmed", "message": _said(_ACTIVATION_UNKNOWN, plugin_name)}
    try:
        if _record_for(plugin_name, mark).get("activated"):  # another install finished it first
            return {"activation": "active"}
        if not _keep_aside(plugin_name, mark) or not _write_cache(record_name, {"pending": True, "key": mark}):
            return {"activation": "not_saved", "message": _said(_ACTIVATION_NOT_SAVED, plugin_name)}
        act = activate_key(key, _machine_label(), organization_id)
        if act.get("activated"):
            if not _write_cache(record_name, {**act, "key": mark}):  # the pending record stays, so none spends again
                return {"activation": "not_recorded", "message": _said(_ACTIVATION_NOT_RECORDED, plugin_name)}
            return {"activation": "active"}
        if act.get("errorCategory") != "validation":  # no answer, or a failing server: one may have been spent
            return {"activation": "unconfirmed", "message": _said(_ACTIVATION_UNKNOWN, plugin_name)}
        _forget(record_name)  # the server refused it, so none was spent
        return {**act, "activation": "refused"}
    finally:
        _end_turn(turn)


def _machine_label() -> str:
    """Generate a stable machine identifier for activation tracking."""
    import platform
    import hashlib
    raw = f"{platform.node()}-{platform.system()}-{platform.machine()}"
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


def _activation_of(plugin_name: str, key: str, manifest: dict) -> dict:
    """This install's activation, for a check that lets the plugin dock: its state and, when it isn't active, the
    DRAFT line that tells the buyer how to activate it. It reads the record and never spends one."""
    state = activate_once(plugin_name, key, manifest.get("organization_id"))
    line = {"activation_message": state["message"]} if state.get("message") else {}
    return {"activation": state["activation"], **line}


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
            "message": _said_quoted(_NEEDS_KEY, plugin_name) + _ADD_KEY,
        }

    if not force_revalidate:
        cached = _read_cache(plugin_name)
        if cached:
            age = time.time() - cached.get("_cached_at", 0)
            if age < _CACHE_TTL and cached.get("valid"):
                return {"allowed": True, "reason": "cached_valid", "age_hours": round(age / 3600, 1),
                        **_activation_of(plugin_name, key, manifest)}

    result = validate_key(key, manifest.get("organization_id"))

    if result["valid"]:
        _write_cache(plugin_name, result)

        activation = activate_once(plugin_name, key, manifest.get("organization_id"))  # it never spends one here
        if activation.get("message"):
            log.warning("%s", activation["message"])
            activation["activation_message"] = activation["message"]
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
                    **_activation_of(plugin_name, key, manifest),
                }
        return {
            "allowed": False,
            "reason": "unreachable_no_cache",
            "message": _said_quoted(_CANT_CHECK, plugin_name),
        }

    return {
        "allowed": False,
        "reason": "invalid_key",
        "message": _said_quoted(_NOT_VALID, plugin_name, status=result.get("status")),
    }
