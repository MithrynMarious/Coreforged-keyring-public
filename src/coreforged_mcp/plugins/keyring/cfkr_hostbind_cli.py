#!/usr/bin/env python3
"""List, bind and unbind the hosts a secret may be sent to.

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
import cfkr_control_signing as control_signing  # noqa: E402  (sign what bind writes)

# The manifest the server reads: ~/.coreforged/keyring first (where consolidate.py
# writes), else the plugin dir — resolved exactly as server.MANIFEST_PATH.
DEFAULT_MANIFEST = resolve_path("secret_manifest.json", _KEYRING_DIR)


def _load(path: str) -> dict:
    if not os.path.exists(path):
        return {"secrets": {}}
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _save(path: str, doc: dict) -> None:
    control_signing.check_before_write(path)  # a manifest edited on disk is refused, never blessed
    # A temp file of its own, beside the manifest: two writes at once can't share one half-written file.
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(os.path.abspath(path)), prefix=os.path.basename(path) + ".",
                               suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:  # the text file's bytes, and the only bytes signed
            data = (json.dumps(doc, indent=2, ensure_ascii=False) + "\n").replace("\n", os.linesep).encode("utf-8")
            f.write(data)
        os.replace(tmp, path)
        control_signing.record_write(path, data)  # the binding a person just made reads back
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


class Refused(Exception):
    """A bind or unbind that was not asked about, or not answered. The message says why, and that nothing was changed."""


def _problem(kind: str, doc: dict, args) -> str | None:
    """Why the command can't be done, in a line, or None: the checks that need no write and no answer, so a command
    refused for one of them asks nothing."""
    entry = _entry(doc, args.secret)
    if entry is None:
        return f"'{args.secret}' is not in the manifest."
    if kind == "bind":
        bad = [h for h in args.hosts if not _valid_host(h)]
        if bad:
            return f"not valid host(s): {', '.join(bad)}"
        # A wildcard is refused whenever the secret is (or becomes) custom — not only
        # when --custom is on this same command. A custom secret must be
        # bound to exact hosts so a caller cannot pick any tenant under a wildcard.
        after = set(entry.get("hosts", [])) | set(args.hosts)
        if (args.custom or bool(entry.get("custom"))) and any("*" in h for h in after):
            return "a custom secret must be bound to exact hosts, not a wildcard."
    return None


def _widening(kind: str, args):
    """(what the command does, the question to put) when the command lets a key go further than it could, else None.
    A bind adds hosts to where the key may be sent, and --custom lets a caller choose among them; an unbind that names no
    host clears the binding. An unbind that names hosts only takes them off the list, which narrows where the key may
    go, as taking a key off the ring does, so it is not asked about. Decided from the command alone, so it needs neither
    the manifest nor the lock."""
    secret = args.secret
    if kind == "bind":
        hosts = ", ".join(args.hosts)
        custom = bool(args.custom)
        what = f"binding '{secret}' to {hosts}" + (" and marking it custom" if custom else "")
        does = (f"This lets '{secret}' be sent to {hosts}"
                + (", and marks it custom, so a caller may choose which of its bound hosts it goes to" if custom else "")
                + ". Bind a key only to hosts you trust with it.")
    elif not args.hosts:
        what = f"clearing the hosts '{secret}' is bound to"
        # Both halves are printed, whichever key it is: the question is decided from the command alone, before the lock.
        does = (f"This clears the hosts '{secret}' is bound to. A custom key is then refused for every host until you "
                "bind one again; a key for a service the KeyRing knows goes only to that service's own host.")
    else:
        return None
    return what, f"{does} To go on, type the key's name, {secret}, and press Enter. To stop, press Enter alone: "


def _command(kind: str, args) -> str:
    """The command to run at a terminal: this one, as it was given."""
    import cfkr_intake as intake
    parts = ["coreforged-mcp keyring", kind, intake._quoted(args.secret), *(intake._quoted(h) for h in args.hosts)]
    if kind == "bind" and args.custom:
        parts.append("--custom")
    return " ".join(parts)


def ask_first(kind: str, doc, args) -> None:
    """Take the terminal and the typed answer a command needs when it lets a key go further (``_widening``), before the
    records' lock is taken and before anything is written or signed: the lock is never held across a prompt, and a
    manifest is re-signed only after the answer. The same terminal check and typed answer as the other gates
    (cfkr_intake._ask_typed). A command that something else refuses (``_problem``), or that was read from a manifest
    that can't be read (``doc`` None), asks nothing here; cmd_bind and cmd_unbind ask again when it was not asked.
    Raises Refused. Sets ``args.asked`` once the command may go on."""
    if getattr(args, "asked", False):
        return
    plan = _widening(kind, args)
    if plan is None:
        args.asked = True
        return
    if doc is None or _problem(kind, doc, args):
        return
    import cfkr_intake as intake
    what, question = plan
    if not intake._stdin_is_terminal():
        aside = ("To take off only some of its hosts, name them after the key's name. That needs no terminal.\n"
                 if kind == "unbind" else "")
        raise Refused(f"{what} needs a person at a real terminal, and stdin here is not one (piped input, Git Bash's "
                      "own window and agent shells all count as not one). Open PowerShell, cmd or macOS Terminal "
                      f"yourself and run this there:\n    {_command(kind, args)}\n{aside}Nothing was changed.")
    try:
        intake._ask_typed(question, args.secret, "nothing was changed")
    except intake.IntakeError as e:
        raise Refused(str(e)) from None
    args.asked = True


def _try_load(path: str):
    """The manifest as it reads now, or None when it can't be read: for the question, which is asked outside the lock."""
    try:
        doc = _load(path)
    except (OSError, ValueError):
        return None
    return doc if isinstance(doc, dict) else None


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
    problem = _problem("bind", doc, args)
    if problem:
        print(f"error: {problem}", file=sys.stderr)
        return 1
    try:
        ask_first("bind", doc, args)  # the entry points ask before the lock; a caller that did not is asked here
    except Refused as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    entry = _entry(doc, args.secret)
    before = list(entry.get("hosts", []))
    after = sorted(set(before) | set(args.hosts))
    entry["hosts"] = after
    custom_note = "custom: unchanged"
    if args.custom:
        entry["custom"] = True
        custom_note = "custom: true"
    _save(args.manifest, doc)
    print(f"bound {args.secret}: {before or '(none)'} -> {after} ({custom_note})")
    return 0


def cmd_unbind(doc: dict, args) -> int:
    problem = _problem("unbind", doc, args)
    if problem:
        print(f"error: {problem}", file=sys.stderr)
        return 1
    try:
        ask_first("unbind", doc, args)  # naming hosts only takes them off, which asks nothing; clearing the binding asks
    except Refused as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    entry = _entry(doc, args.secret)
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
    if args.func in (cmd_bind, cmd_unbind):
        try:  # the terminal and the typed answer come first, outside the lock, which is never held across a prompt
            ask_first(args.command, _try_load(args.manifest), args)
        except Refused as e:
            print(f"error: {e}", file=sys.stderr)
            return 1
    # bind and unbind read and write the manifest under the records' lock, as intake and removal do; list writes nothing
    with crypto.records_lock() if args.func in (cmd_bind, cmd_unbind) else contextlib.nullcontext():
        doc = _load(args.manifest)
        try:
            return args.func(doc, args)
        except control_signing.ControlFileRefused as e:
            print(refused_message(args.manifest, e), file=sys.stderr)
            return 1


def refused_message(manifest: str, e: Exception) -> str:
    """One plain line for a write the signature check refused: the file, and why (which names the re-sign command)."""
    if isinstance(e, control_signing.ChangedWhileWritten):  # the change landed, then the file changed under it
        return f"error: your change was written to '{manifest}', but {e}"
    return f"error: nothing was written to '{manifest}': {e}"


if __name__ == "__main__":
    raise SystemExit(main())
