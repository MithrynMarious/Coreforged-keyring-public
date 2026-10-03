#!/usr/bin/env python3
"""Add a secret to the KeyRing from a file and grant it to a caller (KEYRING-220 S-44).

The door for a machine's own key, such as a second machine's service-account key:

    python -m coreforged_mcp.plugins.keyring.intake add example-service-sa-key \\
        --from-file /path/to/key.json --grant teammate

The value is read from the file and encrypted into the store the keyring server reads
(KEYRING_SECRET_STORE when set, else ~/.coreforged/keyring). It is never printed, logged
or echoed: the output names only the secret, the store and the grant. The grant goes to
the principal the launch name maps to (caller_aliases.json), which is the one the server
checks when it is launched with COREFORGED_CALLER set to that name. Delete the source
file once the key is on the ring.
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import sys

_KEYRING_DIR = os.path.dirname(os.path.abspath(__file__))
if _KEYRING_DIR not in sys.path:
    sys.path.insert(0, _KEYRING_DIR)

from crypto import _restrict_file_permissions, decrypt_store, encrypt_store  # noqa: E402
from keyring_paths import principal_for, resolve_path, user_keyring_dir  # noqa: E402
import cli_adapters  # noqa: E402

_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
_CALLER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.@+-]{0,127}$")
_SERVICE = re.compile(r"^[a-z0-9_-]+$")
_MAX_BYTES = 64 * 1024
# 'default' is the principal a launch with no COREFORGED_CALLER runs as, and _default is
# what an unlisted caller falls back to, so a grant to either would hand the key to any
# process on the machine. keyring_run_cli never serves the admin principal.
_NOT_A_CALLER = {"default", "_default", "admin", "_admin"}


class IntakeError(Exception):
    """A refusal. Its message never carries the secret value."""


def _store_path() -> tuple[str, str]:
    """(the store the server reads today, where intake writes it)."""
    configured = os.environ.get("KEYRING_SECRET_STORE", "").strip()
    if configured:
        return configured, configured
    return (resolve_path(".secrets.json", _KEYRING_DIR),
            os.path.join(user_keyring_dir(), ".secrets.json"))


def _state_path(filename: str) -> tuple[str, str]:
    """(the copy the server reads today, the copy intake writes in the user keyring dir).
    Intake seeds from the first, so a bare-plugin layout keeps its entries when the user
    dir's copy takes over."""
    return resolve_path(filename, _KEYRING_DIR), os.path.join(user_keyring_dir(), filename)


def _read_value(path: str) -> str:
    try:
        size = os.path.getsize(path)
    except OSError:
        raise IntakeError(f"'{path}' is not a readable file.") from None
    if size > _MAX_BYTES:
        raise IntakeError(f"'{path}' is {size} bytes; a KeyRing secret is at most {_MAX_BYTES}.")
    with open(path, "rb") as f:
        raw = f.read()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise IntakeError(f"'{path}' is not UTF-8 text.") from None
    value = text.strip()
    if not value:
        raise IntakeError(f"'{path}' is empty.")
    return value


def _load_store(path: str) -> dict:
    """The secrets in the store at ``path``. A store that exists but cannot be read is
    refused, never replaced: that would drop every key already on the ring."""
    if not os.path.exists(path):
        return {}
    try:
        with open(path, encoding="utf-8") as f:
            raw = f.read()
        json.loads(raw)
    except (OSError, ValueError) as e:
        raise IntakeError(f"the store at '{path}' could not be read ({type(e).__name__}); "
                          "nothing was written.") from None
    try:
        data = decrypt_store(raw)
    except Exception as e:
        raise IntakeError(f"the store at '{path}' could not be decrypted ({type(e).__name__}); "
                          "nothing was written. Check that ~/.coreforged/keyring/.master_key is "
                          "the key that encrypted it.") from None
    if not isinstance(data, dict):
        raise IntakeError(f"the store at '{path}' is not a JSON object; nothing was written.")
    return data


def _write_store(path: str, secrets: dict) -> None:
    """Encrypt and write the store in one replace, so a failed write leaves the old store."""
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    blob = encrypt_store(secrets)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(blob)
    _restrict_file_permissions(tmp)
    os.replace(tmp, path)
    _restrict_file_permissions(path)


def _read_json(path: str) -> dict:
    if not os.path.exists(path):
        return {}
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError) as e:
        raise IntakeError(f"'{path}' could not be read ({type(e).__name__}); nothing was written.") from None
    if not isinstance(data, dict):
        raise IntakeError(f"'{path}' is not a JSON object; nothing was written.")
    return data


def _write_json(path: str, doc: dict) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(doc, f, indent=2, ensure_ascii=False)
        f.write("\n")
    os.replace(tmp, path)


def _cli_services_for(name: str) -> list[str]:
    return sorted(s for s, cfg in cli_adapters.load().adapters.items() if cfg["secret_name"] == name)


def _manifest_with(doc: dict, name: str, service: str, description: str | None) -> dict:
    secrets = doc.setdefault("secrets", {})
    today = datetime.date.today().isoformat()
    if isinstance(secrets, list):
        old = next((e for e in secrets if isinstance(e, dict) and e.get("name") == name), None)
        entry = old if old is not None else {"name": name}
        if old is None:
            secrets.append(entry)
    elif isinstance(secrets, dict):
        entry = secrets.setdefault(name, {})
        if not isinstance(entry, dict):
            entry = secrets[name] = {}
    else:
        raise IntakeError("the manifest's 'secrets' entry is neither a map nor a list; nothing was written.")
    # Keep what the entry already says (hosts, custom, expires); record the intake.
    entry["service"] = service
    entry["description"] = description or entry.get("description") or f"{service} key (intake)"
    entry.setdefault("added", today)
    entry["updated"] = today
    entry["via"] = "intake"
    return doc


def _permissions_with(perms: dict, principal: str, name: str) -> dict:
    perms.setdefault("_default", [])
    grants = perms.get(principal)
    if not isinstance(grants, list):
        grants = []
    if name not in grants:
        grants.append(name)
    perms[principal] = grants
    return perms


def cmd_add(args) -> int:
    name, caller = args.name, args.grant
    if not _NAME.match(name):
        raise IntakeError(f"'{name}' is not a secret name (letters, digits, '.', '_' and '-').")
    if not _CALLER.match(caller):
        raise IntakeError(f"'{caller}' is not a caller name.")
    principal = principal_for(caller, resolve_path("caller_aliases.json", _KEYRING_DIR))
    if caller.lower() in _NOT_A_CALLER or principal.lower() in _NOT_A_CALLER or principal == "*":
        raise IntakeError(f"'{caller}' is not a caller you can grant to: a key goes to a named "
                          "caller, which the gateway is launched as (COREFORGED_CALLER).")
    uses = _cli_services_for(name)
    service = args.service or (uses[0] if uses else "unknown")
    if not _SERVICE.match(service) or service == "git-signing":
        raise IntakeError(f"'{service}' is not a service intake records.")

    # Read and check everything before writing anything, so a refusal leaves no half-intake.
    value = _read_value(args.from_file)
    store_source, store_target = _store_path()
    secrets = _load_store(store_source)
    replaced = name in secrets
    if replaced and not args.replace:
        raise IntakeError(f"'{name}' is already on the ring; pass --replace to overwrite it.")
    manifest_source, manifest_target = _state_path("secret_manifest.json")
    manifest = _manifest_with(_read_json(manifest_source), name, service, args.description)
    perms_source, perms_target = _state_path("permissions.json")
    perms = _permissions_with(_read_json(perms_source), principal, name)

    secrets[name] = value
    _write_store(store_target, secrets)
    _write_json(manifest_target, manifest)
    _write_json(perms_target, perms)

    print(f"{'replaced' if replaced else 'added'} '{name}' in the KeyRing store (encrypted): {store_target}")
    alias = f" (the launch name '{caller}' maps to it)" if principal != caller else ""
    print(f"granted '{name}' to '{principal}'{alias}")
    if uses:
        print(f"CLI service(s) that use it: {', '.join(uses)}")
    print(f"Restart the gateway so it reads the new key, launched with COREFORGED_CALLER={caller}.")
    print(f"Then delete the source file: {os.path.abspath(args.from_file)}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m coreforged_mcp.plugins.keyring.intake",
        description="Add a secret to the KeyRing from a file and grant it to a caller. "
                    "The value is never printed.")
    sub = parser.add_subparsers(dest="command", required=True)
    add = sub.add_parser("add", help="add (or --replace) a secret and grant it")
    add.add_argument("name", help="the secret's name, e.g. example-service-sa-key")
    add.add_argument("--from-file", required=True, help="file holding the value (UTF-8 text)")
    add.add_argument("--grant", required=True, help="the caller (COREFORGED_CALLER) that may use it")
    add.add_argument("--service", help="service recorded in the manifest (default: the CLI "
                                       "adapter that uses this secret, else 'unknown')")
    add.add_argument("--description", help="description recorded in the manifest")
    add.add_argument("--replace", action="store_true", help="overwrite a secret already on the ring")
    add.set_defaults(func=cmd_add)
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except IntakeError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
