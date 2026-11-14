"""First-run welcome experience for CoreforgedMCP.

Sierra-style product manual greeting: warm, proud, informative.
Shows once per install, then writes a marker so subsequent runs skip it.
"""

import json
import os
import sys


MARKER_DIR = os.path.join(os.path.expanduser("~"), ".coreforged")
MARKER_FILE = os.path.join(MARKER_DIR, ".first_run_complete")

_PLUGIN_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "plugins")
_USER_PLUGIN_DIR = os.path.join(MARKER_DIR, "plugins")

PRODUCTS_URL = "https://coreforged.com/products"

_PLUGIN_WELCOMES = {
    "keyring": {
        "tagline": "your agent's credential manager",
        "description": (
            "KeyRing keeps API keys off the conversation floor and makes\n"
            "  authenticated calls on your behalf. Every secret stays sealed;\n"
            "  only the response comes back."
        ),
        "tools": [
            ("keyring_list_available", "see your secrets (names only, never values)"),
            ("keyring_authenticated_request", "call APIs with managed credentials"),
            ("keyring_checkout_history", "audit who accessed what and when"),
        ],
    },
}


def _supports_unicode() -> bool:
    enc = (getattr(sys.stdout, "encoding", "") or "").lower().replace("-", "")
    return enc in ("utf8", "utf16", "utf32", "utf8sig")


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


def _discover_installed_plugins() -> list[dict]:
    plugins = []
    for search_dir in [_PLUGIN_DIR, _USER_PLUGIN_DIR]:
        if not os.path.isdir(search_dir):
            continue
        for entry in os.listdir(search_dir):
            if entry.startswith("_"):
                continue
            manifest_path = os.path.join(search_dir, entry, "plugin.json")
            if not os.path.isfile(manifest_path):
                continue
            try:
                with open(manifest_path, encoding="utf-8") as f:
                    plugins.append(json.load(f))
            except (json.JSONDecodeError, OSError):
                pass
    return plugins


def _build_welcome(use_color: bool) -> str:
    plugins = _discover_installed_plugins()
    plugin_names = [p.get("name", "") for p in plugins]
    use_unicode = _supports_unicode()

    if use_color:
        GOLD = "\033[33;1m"
        WHITE = "\033[37;1m"
        CYAN = "\033[36m"
        DIM = "\033[2m"
        RESET = "\033[0m"
    else:
        GOLD = WHITE = CYAN = DIM = RESET = ""

    HBAR = "=" if not use_unicode else "═"
    LBAR = "-" if not use_unicode else "─"
    BULLET = "*" if not use_unicode else "•"
    HAMMER = "#" if not use_unicode else "⚒"
    DASH = "--" if not use_unicode else "—"

    W = 58
    top = f"{GOLD}{HBAR * (W + 2)}{RESET}"
    bot = f"{GOLD}{HBAR * (W + 2)}{RESET}"
    sep = f"{GOLD}{LBAR * (W + 2)}{RESET}"

    def line(text="", center=False):
        if center:
            padded = text.center(W)
        else:
            padded = text.ljust(W)
        return f"  {padded}  "

    lines = []
    lines.append("")
    lines.append(f"  {top}")
    lines.append(line())
    lines.append(f"  {GOLD}{(HAMMER + '  C O R E F O R G E D  ' + HAMMER).center(W)}{RESET}  ")
    lines.append(line())
    lines.append(f"  {sep}")
    lines.append(line())

    installed_names = [p.get("name", "unknown") for p in plugins]
    plugin_label = ", ".join(
        _PLUGIN_WELCOMES.get(n, {}).get("tagline", n) if n in _PLUGIN_WELCOMES else n
        for n in installed_names
    ) if installed_names else "gateway"

    if len(installed_names) == 1 and installed_names[0] in _PLUGIN_WELCOMES:
        pw = _PLUGIN_WELCOMES[installed_names[0]]
        product_name = installed_names[0].title()
        lines.append(line(f"Thank you for installing CoreforgedMCP with {product_name}."))
        lines.append(line())
        # The KeyRing comes free with the gateway, so the banner says it is installed, not purchased.
        lines.append(line(f"{product_name} is installed {DASH} {pw['tagline']}. It runs as a"))
        lines.append(line(f"plugin inside CoreforgedMCP, a gateway that docks AI plugins"))
        lines.append(line(f"behind a single endpoint. One install, one connection {DASH} every"))
        lines.append(line(f"plugin you add shares the gateway."))
        lines.append(line())
        for desc_line in pw["description"].split("\n"):
            lines.append(line(desc_line))
    else:
        lines.append(line("Thank you for installing CoreforgedMCP."))
        lines.append(line())
        lines.append(line("CoreforgedMCP is a plug-and-play gateway for AI plugins."))
        lines.append(line(f"One install, one connection {DASH} every plugin you add shares"))
        lines.append(line("the gateway."))

    lines.append(line())
    lines.append(line("Every CoreForged product is built with the same conviction:"))
    lines.append(line("your agent should be more capable tomorrow than it was"))
    lines.append(line("yesterday, and it should never have to compromise security"))
    lines.append(line("to get there."))
    lines.append(line())
    lines.append(f"  {WHITE}{'Welcome to the CoreForged family.'.center(W)}{RESET}  ")
    lines.append(line())
    lines.append(f"  {sep}")

    for pname in installed_names:
        pw = _PLUGIN_WELCOMES.get(pname)
        if not pw:
            continue
        lines.append(line())
        lines.append(f"  {WHITE}{f'YOUR {pname.upper()} INCLUDES:'.ljust(W)}{RESET}  ")
        lines.append(line())
        for tool_name, tool_desc in pw["tools"]:
            lines.append(f"  {CYAN}  {BULLET} {tool_name:<35s}{RESET}{DIM}{tool_desc}{RESET}")
        lines.append(line())

    lines.append(f"  {sep}")
    lines.append(line())
    lines.append(line("CoreforgedMCP is plug-and-play for AI. As new plugins ship,"))
    lines.append(line(f"they dock into the same gateway {DASH} no extra wiring."))
    lines.append(line())
    lines.append(f"  {DIM}{'Browse plugins: ' + PRODUCTS_URL}{RESET}")
    lines.append(line())
    lines.append(f"  {bot}")
    lines.append("")
    # Both paths, one for each Claude app, each command whole on its line. Claude Desktop's ends as init --client
    # claude-desktop does (INIT_RELOAD_DESKTOP), and init's line for a person who chose no app names the same two.
    lines.append(f"  {WHITE}Next:{RESET} in {WHITE}Claude Code{RESET}, run {CYAN}coreforged-mcp init{RESET} to add the")
    lines.append("  gateway to your project, then restart the program you use")
    lines.append("  to access your AI.")
    lines.append(f"  In {WHITE}Claude Desktop{RESET}, run")
    lines.append(f"  {CYAN}coreforged-mcp init --client claude-desktop{RESET}, then")
    lines.append("  restart the program you use to access your AI: quit Claude")
    lines.append("  Desktop completely and open it again.")
    lines.append("")

    return "\n".join(lines)


def is_first_run() -> bool:
    return not os.path.isfile(MARKER_FILE)


def mark_first_run_complete():
    """Note that the welcome has been shown, where that can be written. Where it can't, as for an agent kept to its
    project, the command goes on, and the welcome shows again next time."""
    try:
        os.makedirs(MARKER_DIR, exist_ok=True)
        with open(MARKER_FILE, "w", encoding="utf-8") as f:
            f.write("1\n")
    except OSError:
        pass


def show_welcome(quiet: bool = False):
    """Show the first-run welcome if applicable. Returns True if shown."""
    if not is_first_run():
        return False
    if quiet:
        mark_first_run_complete()
        return False

    use_color = _supports_color()
    text = _build_welcome(use_color)
    try:
        print(text)
    except UnicodeEncodeError:
        print(text.encode("ascii", errors="replace").decode("ascii"))
    mark_first_run_complete()
    return True
