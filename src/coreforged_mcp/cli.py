"""CoreforgedMCP CLI — manage the gateway and plugins."""

import argparse
import json
import os
import sys


def cmd_run(args):
    """Start the gateway server."""
    from coreforged_mcp.gateway import gateway
    gateway.run()


def cmd_status(args):
    """Show gateway status without starting the server."""
    from coreforged_mcp.gateway import _discover_plugins, _plugin_status, _loadouts, _load_loadouts
    _load_loadouts()
    registry = _discover_plugins()
    print(f"CoreforgedMCP v{_get_version()}")
    print(f"Discovered plugins: {len(registry)}")
    for name, manifest in registry.items():
        source = manifest.get("_source", "?")
        default = "default" if manifest.get("default") else "opt-in"
        print(f"  {name} ({source}, {default}): {manifest.get('description', '')}")
    if _loadouts:
        print(f"\nLoadouts: {len(_loadouts)}")
        for name, profile in _loadouts.items():
            print(f"  {name}: {profile.get('description', '')}")


def cmd_init(args):
    """Initialize CoreforgedMCP config for this project."""
    mcp_json_path = os.path.join(os.getcwd(), ".mcp.json")

    if os.path.exists(mcp_json_path):
        with open(mcp_json_path, encoding="utf-8") as f:
            config = json.load(f)
    else:
        config = {}

    servers = config.setdefault("mcpServers", {})
    if "coreforged" in servers:
        print("CoreforgedMCP already configured in .mcp.json")
        return

    servers["coreforged"] = {
        "command": "coreforged-mcp",
        "args": ["run"],
    }

    with open(mcp_json_path, "w", encoding="utf-8") as f:
        json.dump(config, f, indent=2)

    print(f"Added CoreforgedMCP to {mcp_json_path}")
    print("Restart Claude Code to load the gateway.")


def cmd_install_plugin(args):
    """Install a plugin from a zip file."""
    import zipfile
    import shutil

    zip_path = args.path
    if not os.path.isfile(zip_path):
        print(f"Error: {zip_path} not found", file=sys.stderr)
        sys.exit(1)

    user_dir = os.path.join(os.path.expanduser("~"), ".coreforged", "plugins")
    os.makedirs(user_dir, exist_ok=True)

    with zipfile.ZipFile(zip_path, "r") as zf:
        names = zf.namelist()
        manifest_candidates = [n for n in names if n.endswith("plugin.json")]
        if not manifest_candidates:
            print("Error: no plugin.json found in archive", file=sys.stderr)
            sys.exit(1)

        manifest_path = manifest_candidates[0]
        manifest_data = json.loads(zf.read(manifest_path))
        plugin_name = manifest_data.get("name", os.path.basename(zip_path).replace(".zip", ""))

        if args.key:
            manifest_data["license_key"] = args.key

        dest = os.path.join(user_dir, plugin_name)
        if os.path.exists(dest):
            shutil.rmtree(dest)

        prefix = os.path.dirname(manifest_path)
        for member in names:
            if prefix and not member.startswith(prefix):
                continue
            rel = member[len(prefix):].lstrip("/") if prefix else member
            if not rel or rel.endswith("/"):
                continue
            target = os.path.join(dest, rel)
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with open(target, "wb") as out:
                out.write(zf.read(member))

        if args.key:
            manifest_out = os.path.join(dest, "plugin.json")
            with open(manifest_out, "w", encoding="utf-8") as f:
                json.dump(manifest_data, f, indent=2)

    print(f"Installed plugin '{plugin_name}' to {dest}")
    print("Restart Claude Code to load the new plugin.")


def _get_version():
    from coreforged_mcp import __version__
    return __version__


def main():
    parser = argparse.ArgumentParser(
        prog="coreforged-mcp",
        description="CoreforgedMCP — one MCP server to dock them all",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {_get_version()}")
    sub = parser.add_subparsers(dest="command")

    sub.add_parser("run", help="Start the gateway server")
    sub.add_parser("status", help="Show discovered plugins and loadouts")
    sub.add_parser("init", help="Add CoreforgedMCP to .mcp.json in the current directory")

    install = sub.add_parser("install-plugin", help="Install a plugin from a zip file")
    install.add_argument("path", help="Path to plugin .zip file")
    install.add_argument("--key", help="License key for paid plugins")

    args = parser.parse_args()

    commands = {
        "run": cmd_run,
        "status": cmd_status,
        "init": cmd_init,
        "install-plugin": cmd_install_plugin,
    }

    if args.command in commands:
        commands[args.command](args)
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
