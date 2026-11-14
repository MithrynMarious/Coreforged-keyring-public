"""Guided first-run setup for CoreforgedMCP.

Walks a new user through directory creation, MCP config wiring,
and optional KeyRing onboarding. Works interactively (prompts) or
non-interactively (--auto skips all prompts, applies safe defaults).
"""

import json
import os
import sys

COREFORGED_DIR = os.path.join(os.path.expanduser("~"), ".coreforged")
PLUGINS_DIR = os.path.join(COREFORGED_DIR, "plugins")
LICENSES_DIR = os.path.join(COREFORGED_DIR, "licenses")
KEYRING_DIR = os.path.join(COREFORGED_DIR, "keyring")


def _supports_color() -> bool:
    if os.environ.get("NO_COLOR"):
        return False
    if os.environ.get("CLICOLOR_FORCE", "0") != "0":
        return True
    if not hasattr(sys.stdout, "isatty") or not sys.stdout.isatty():
        return False
    if sys.platform == "win32":
        return os.environ.get("TERM_PROGRAM") or os.environ.get("WT_SESSION") or "ANSICON" in os.environ
    return True


def _color(text: str, code: str, use_color: bool) -> str:
    if not use_color:
        return text
    return f"\033[{code}m{text}\033[0m"


def _prompt(question: str, default: str = "y") -> bool:
    hint = "Y/n" if default == "y" else "y/N"
    try:
        answer = input(f"  {question} [{hint}]: ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        print()
        return default == "y"
    if not answer:
        return default == "y"
    return answer in ("y", "yes")


def _prompt_text(question: str, default: str = "") -> str:
    suffix = f" [{default}]" if default else ""
    try:
        answer = input(f"  {question}{suffix}: ").strip()
    except (EOFError, KeyboardInterrupt):
        print()
        return default
    return answer or default


def _detect_existing() -> dict:
    """Detect existing CoreforgedMCP installation state."""
    state = {
        "dir_exists": os.path.isdir(COREFORGED_DIR),
        "identity_exists": os.path.isfile(os.path.join(COREFORGED_DIR, "identity.json")),
        "keyring_exists": os.path.isdir(KEYRING_DIR),
        "secrets_exist": os.path.isfile(os.path.join(KEYRING_DIR, ".secrets.json")),
        "plugins_exist": os.path.isdir(PLUGINS_DIR) and bool(os.listdir(PLUGINS_DIR)),
        "first_run_marker": os.path.isfile(os.path.join(COREFORGED_DIR, ".first_run_complete")),
    }
    state["is_upgrade"] = state["dir_exists"] and state["first_run_marker"]
    return state


def _find_mcp_config_targets() -> list[dict]:
    """Find all MCP config files that could be wired."""
    targets = []

    cwd_mcp = os.path.join(os.getcwd(), ".mcp.json")
    targets.append({
        "path": cwd_mcp,
        "label": f".mcp.json (current directory)",
        "exists": os.path.isfile(cwd_mcp),
        "type": "claude-code",
    })

    if sys.platform == "win32":
        appdata = os.environ.get("APPDATA", "")
        if appdata:
            desktop_config = os.path.join(appdata, "Claude", "claude_desktop_config.json")
            targets.append({
                "path": desktop_config,
                "label": "Claude Desktop config",
                "exists": os.path.isfile(desktop_config),
                "type": "claude-desktop",
            })
    elif sys.platform == "darwin":
        desktop_config = os.path.expanduser("~/Library/Application Support/Claude/claude_desktop_config.json")
        targets.append({
            "path": desktop_config,
            "label": "Claude Desktop config",
            "exists": os.path.isfile(desktop_config),
            "type": "claude-desktop",
        })
    else:
        desktop_config = os.path.expanduser("~/.config/Claude/claude_desktop_config.json")
        targets.append({
            "path": desktop_config,
            "label": "Claude Desktop config",
            "exists": os.path.isfile(desktop_config),
            "type": "claude-desktop",
        })

    return targets


def _wire_mcp_config(path: str) -> bool:
    """Add coreforged to an MCP config file. Returns True if added."""
    if os.path.isfile(path):
        with open(path, encoding="utf-8") as f:
            config = json.load(f)
    else:
        config = {}

    servers = config.setdefault("mcpServers", {})
    if "coreforged" in servers:
        return False

    servers["coreforged"] = {
        "command": "coreforged-mcp",
        "args": ["run"],
    }

    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(config, f, indent=2)
    return True


def _intake_refusal():
    """The KeyRing's one check on new keys (plugins/keyring/cfkr_intake_gate.py), loaded by path
    as cfmcp_consolidate.py loads it: why no key may be added now, or None."""
    import importlib.util
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "plugins", "keyring",
                        "cfkr_intake_gate.py")
    spec = importlib.util.spec_from_file_location("coreforged_mcp_keyring_intake_gate", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.intake_refusal()


def _setup_keyring_secret(auto: bool, use_color: bool) -> bool:
    """Prompt user to add their first secret to KeyRing. Returns True if added."""
    if auto:
        return False

    refusal = _intake_refusal()
    if refusal:
        print()
        print(f"  {refusal}")
        return False

    print()
    print(_color("  KeyRing — your agent's credential manager", "37;1", use_color))
    print()
    print("  KeyRing stores API keys so your AI agent can make authenticated")
    print("  calls without seeing the secret. Let's add your first one.")
    print()

    if not _prompt("Add a secret to KeyRing now?"):
        print("  Skipped. You can add secrets later with 'coreforged-mcp consolidate'.")
        return False

    name = _prompt_text("Secret name (e.g. github_pat, openai_key)")
    if not name:
        print("  Skipped — no name provided.")
        return False

    service = _prompt_text("Service type (e.g. github, openai, anthropic)", default="generic")

    print()
    print("  Paste the secret value below. It will be stored in your KeyRing")
    print("  and never displayed again.")
    from coreforged_mcp.cfmcp_cli import read_secret, SecretInputError, show_typing_enabled
    try:
        value = read_secret("  Secret value: ", show=show_typing_enabled()).strip()
    except SecretInputError as e:
        print(f"\n  {e}")
        return False

    if not value:
        print("  Skipped — no value provided.")
        return False

    os.makedirs(KEYRING_DIR, exist_ok=True)
    secrets_path = os.path.join(KEYRING_DIR, ".secrets.json")

    # This step is offered only when no store existed when the run began, and the prompts above can take
    # minutes. Look again now: a store that has appeared since is never rewritten here.
    if os.path.exists(secrets_path):
        print("  A KeyRing store appeared while you were answering, so nothing was written.")
        print("  Add this key with: coreforged-mcp keyring add <name> --from-file <file> --grant <caller>")
        return False

    # The KeyRing's one guarded writer: it takes the store's lock and writes an encrypted store, and if one
    # turns up between the look above and the write it keeps every key that is in it.
    from coreforged_mcp.plugins.keyring.cfkr_crypto import (
        StoreDecryptError, StoreWriteRefused, not_written_message, update_store,
    )

    record = {
        "value": value,
        "service": service,
        "description": f"{service} credential added during setup",
    }
    try:
        update_store(secrets_path, {name: record})
    except OSError as e:
        # A replace still refused after update_store's retries, or a folder that can't be written: what `keyring add`
        # says, in its words.
        print(f"  Not stored: {not_written_message(secrets_path, e)}")
        return False
    except (StoreDecryptError, StoreWriteRefused) as e:
        # The store's own words for a newer KeyRing and for a busy store; anything else names only its type.
        said = getattr(e, "needs_gateway_update", False) or isinstance(e, StoreWriteRefused)
        why = str(e) if said else f"the KeyRing store could not be written ({type(e).__name__}); nothing was changed"
        print(f"  Not stored: {why}.")
        return False

    print(f"  Stored '{name}' ({service}) in KeyRing.")
    return True


def run_setup(auto: bool = False):
    """Run the setup wizard."""
    use_color = _supports_color() and not auto

    existing = _detect_existing()

    if existing["is_upgrade"]:
        print()
        print(_color("  CoreforgedMCP — Upgrade Detected", "33;1", use_color))
        print()
        print("  Existing installation found. Checking configuration...")
        print()
    else:
        print()
        print(_color("  CoreforgedMCP — First-Time Setup", "33;1", use_color))
        print()

    # Step 1: Create directory structure
    dirs_created = []
    for d in [COREFORGED_DIR, PLUGINS_DIR, LICENSES_DIR, KEYRING_DIR]:
        if not os.path.isdir(d):
            os.makedirs(d, exist_ok=True)
            dirs_created.append(os.path.basename(d) or ".coreforged")

    if dirs_created:
        print(f"  Created ~/.coreforged/ directories: {', '.join(dirs_created)}")
    else:
        print("  ~/.coreforged/ directory structure already exists.")

    # Step 2: Wire MCP config
    targets = _find_mcp_config_targets()
    wired = []
    skipped_existing = []

    for target in targets:
        if target["exists"]:
            try:
                with open(target["path"], encoding="utf-8") as f:
                    cfg = json.load(f)
                if "coreforged" in cfg.get("mcpServers", {}):
                    skipped_existing.append(target["label"])
                    continue
            except (json.JSONDecodeError, OSError):
                pass

        if auto or _prompt(f"Add CoreforgedMCP to {target['label']}?"):
            if _wire_mcp_config(target["path"]):
                wired.append(target["label"])
                print(f"  Added gateway to {target['label']}.")
            else:
                skipped_existing.append(target["label"])

    if skipped_existing:
        for label in skipped_existing:
            print(f"  {label}: already configured.")

    # Step 3: KeyRing first secret
    if existing["secrets_exist"]:
        print("  KeyRing secrets already configured.")
    else:
        _setup_keyring_secret(auto, use_color)

    # Step 4: Identity check
    if existing["identity_exists"]:
        from coreforged_mcp.cfmcp_identity import load_identity, format_identity_line
        try:
            identity = load_identity()
        except Exception as e:
            if not getattr(e, "needs_gateway_update", False):
                raise
            print(f"  Identity: could not be read: {e}")
        else:
            print(f"  Identity: {format_identity_line(identity)}")
    else:
        print("  No identity claimed. If you purchased a product, run:")
        print("    coreforged-mcp claim")
        print("  (find your Activation code on the activation page after purchase)")

    # Summary
    print()
    print(_color("  Setup complete.", "32;1", use_color))
    print()

    if wired:
        print("  Restart the program you use to access your AI, so it loads the gateway.")
    elif not skipped_existing:
        print("  Run 'coreforged-mcp init' in your project directory to wire the gateway.")

    print("  Run 'coreforged-mcp status' to see installed plugins.")
    print()
