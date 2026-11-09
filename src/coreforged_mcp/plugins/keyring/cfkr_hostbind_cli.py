#!/usr/bin/env python3
"""List, bind and unbind the hosts a secret may be sent to (KEYRING-220 S-65).

A secret's host binding lives in ``secret_manifest.json`` under its ``hosts`` key.
The server refuses a caller-directed request to any host not in the list (exact, or
a single leading ``*.`` wildcard). This is the product surface for managing those
bindings so customers do not hand-edit the manifest; it prints what changed and
never reads or prints a secret value — the manifest holds names and hosts only.

    python -m coreforged_mcp.plugins.keyring.hostbind_cli list [secret]
    python -m coreforged_mcp.plugins.keyring.hostbind_cli bind <secret> <host> [host ...]
    python -m coreforged_mcp.plugins.keyring.hostbind_cli unbind <secret> [host ...]

``--manifest PATH`` overrides the manifest (default: the one the server reads —
~/.coreforged/keyring/secret_manifest.json on a consolidated install, else the one
beside this file). ``bind --custom`` also marks the secret custom, opening the
generic caller-directed path; a custom secret is refused a wildcard host, so a
caller cannot pick any tenant under a wildcard.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile

_KEYRING_DIR = os.path.dirname(os.path.abspath(__file__))
if _KEYRING_DIR not in sys.path:
    sys.path.insert(0, _KEYRING_DIR)

from cfkr_keyring_paths import resolve_path  # noqa: E402  (the server's own resolver)
import cfkr_control_signing as control_signing  # noqa: E402  (S-02: sign what bind writes)

# The manifest the server reads: ~/.coreforged/keyring first (where consolidate.py
# writes), else the plugin dir — resolved exactly as server.MANIFEST_PATH (S-65 r4).
DEFAULT_MANIFEST = resolve_path("secret_manifest.json", _KEYRING_DIR)


def _load(path: str) -> dict:
    if not os.path.exists(path):
        return {"secrets": {}}
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _save(path: str, doc: dict) -> None:
    control_signing.check_before_write(path)  # S-02: a manifest edited on disk is refused, never blessed
    # A temp file of its own, beside the manifest: two writes at once can't share one half-written file.
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(os.path.abspath(path)), prefix=os.path.basename(path) + ".",
                               suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:  # the text file's bytes, and the only bytes signed
            data = (json.dumps(doc, indent=2, ensure_ascii=False) + "\n").replace("\n", os.linesep).encode("utf-8")
            f.write(data)
        os.replace(tmp, path)
        control_signing.record_write(path, data)  # S-02: the binding a person just made reads back
    except BaseException:
        # A write that didn't land leaves nothing beside the manifest, which is as it was.
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def _entry(doc: dict, secret: str) -> dict | None:
    secrets = doc.get("secrets", {})
    if isinstance(secrets, dict):
        return secrets.get(secret)
    if isinstance(secrets, list):
        for e in secrets:
            if isinstance(e, dict) and e.get("name") == secret:
                return e
    return None


def _valid_host(host: str) -> bool:
    """A hostname or a single leading ``*.`` wildcard — no scheme, path, port,
    userinfo, whitespace or bare-IP surprises."""
    h = host.strip()
    if not h or any(c in h for c in "/:@ \t") or any(ord(c) < 0x20 for c in h):
        return False
    if h == "localhost":
        return True
    if h.startswith("*."):
        h = h[2:]
    return bool(h) and "*" not in h and "." in h


def cmd_list(doc: dict, args) -> int:
    secrets = doc.get("secrets", {})
    names = [args.secret] if args.secret else sorted(
        secrets if isinstance(secrets, dict) else [e.get("name") for e in secrets])
    for name in names:
        entry = _entry(doc, name)
        if entry is None:
            print(f"{name}: (not in manifest)")
            continue
        hosts = entry.get("hosts")
        custom = " custom" if entry.get("custom") else ""
        print(f"{name} [{entry.get('service', '?')}{custom}]: "
              f"{', '.join(hosts) if hosts else '(no binding)'}")
    return 0


def cmd_bind(doc: dict, args) -> int:
    entry = _entry(doc, args.secret)
    if entry is None:
        print(f"error: '{args.secret}' is not in the manifest.", file=sys.stderr)
        return 1
    bad = [h for h in args.hosts if not _valid_host(h)]
    if bad:
        print(f"error: not valid host(s): {', '.join(bad)}", file=sys.stderr)
        return 1
    before = list(entry.get("hosts", []))
    after = sorted(set(before) | set(args.hosts))
    # A wildcard is refused whenever the secret is (or becomes) custom — not only
    # when --custom is on this same command (S-65 r2 #10). A custom secret must be
    # bound to exact hosts so a caller cannot pick any tenant under a wildcard.
    will_be_custom = args.custom or bool(entry.get("custom"))
    if will_be_custom and any("*" in h for h in after):
        print("error: a custom secret must be bound to exact hosts, not a wildcard.",
              file=sys.stderr)
        return 1
    entry["hosts"] = after
    custom_note = "custom: unchanged"
    if args.custom:
        entry["custom"] = True
        custom_note = "custom: true"
    _save(args.manifest, doc)
    print(f"bound {args.secret}: {before or '(none)'} -> {after} ({custom_note})")
    return 0


def cmd_unbind(doc: dict, args) -> int:
    entry = _entry(doc, args.secret)
    if entry is None:
        print(f"error: '{args.secret}' is not in the manifest.", file=sys.stderr)
        return 1
    before = list(entry.get("hosts", []))
    bound = "hosts" in entry
    if args.hosts and bound:
        after = [h for h in before if h not in set(args.hosts)]
        entry["hosts"] = after
    else:
        after = []
        entry.pop("hosts", None)
    _save(args.manifest, doc)
    # Naming every bound host leaves "hosts": [], which the server reads as a binding to no host at all, so the
    # line shows the list that is left. Naming none removes the binding. A secret with no binding keeps none:
    # unbind never creates a binding it was asked to shrink.
    print(f"unbound {args.secret}: {before or '(none)'} -> {after if args.hosts and bound else '(no binding)'}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Manage keyring host bindings.")
    parser.add_argument("--manifest", default=DEFAULT_MANIFEST)
    sub = parser.add_subparsers(dest="command", required=True)

    p_list = sub.add_parser("list", help="show bindings")
    p_list.add_argument("secret", nargs="?")
    p_list.set_defaults(func=cmd_list)

    p_bind = sub.add_parser("bind", help="add host(s) to a secret's binding")
    p_bind.add_argument("secret")
    p_bind.add_argument("hosts", nargs="+")
    p_bind.add_argument("--custom", action="store_true",
                        help="also mark the secret custom, opening the generic caller-directed "
                             "path (off by default; refused with a wildcard host)")
    p_bind.set_defaults(func=cmd_bind)

    p_unbind = sub.add_parser("unbind", help="remove host(s), or clear the binding")
    p_unbind.add_argument("secret")
    p_unbind.add_argument("hosts", nargs="*")
    p_unbind.set_defaults(func=cmd_unbind)

    args = parser.parse_args(argv)
    import contextlib
    import cfkr_crypto as crypto
    # bind and unbind read and write the manifest under the records' lock, as intake and removal do; list writes nothing
    with crypto.records_lock() if args.func in (cmd_bind, cmd_unbind) else contextlib.nullcontext():
        doc = _load(args.manifest)
        try:
            return args.func(doc, args)
        except control_signing.ControlFileRefused as e:
            print(refused_message(args.manifest, e), file=sys.stderr)
            return 1


def refused_message(manifest: str, e: Exception) -> str:
    """One plain line for a write S-02 refused: the file, and why (which names the re-sign command)."""
    if isinstance(e, control_signing.ChangedWhileWritten):  # the change landed, then the file changed under it
        return f"error: your change was written to '{manifest}', but {e}"
    return f"error: nothing was written to '{manifest}': {e}"


if __name__ == "__main__":
    raise SystemExit(main())
