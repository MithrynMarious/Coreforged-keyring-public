"""Post-success menu system — the emotional loop.

After a tool succeeds (sweep, health check, rotation), surface a brief
menu of other available tools and CoreForged products the customer hasn't
tried yet. Each new tool success re-triggers the menu.

The loop: success → discover Tool B was included → relief → menu shows
"we offer even more" → trust becomes expansion.
"""

import json
import os
from datetime import datetime, timezone


COREFORGED_DIR = os.path.join(os.path.expanduser("~"), ".coreforged")
USAGE_FILE = os.path.join(COREFORGED_DIR, "tool_usage.json")
PRODUCTS_URL = "https://coreforged.com/products"

KEYRING_TOOLS = [
    {
        "id": "sweep",
        "name": "Credential Sweeper",
        "command": "coreforged-mcp scan",
        "description": "Find API keys scattered across your filesystem",
    },
    {
        "id": "health",
        "name": "Health Check",
        "command": "coreforged-mcp health",
        "description": "See expired, stale, or missing credentials at a glance",
    },
    {
        "id": "rotate",
        "name": "Key Rotation",
        "command": "coreforged-mcp rotate-key",
        "description": "Rotate the master encryption key with automatic backup",
    },
    {
        "id": "expiration",
        "name": "Expiration Tracking",
        "command": "keyring_expiration_check",
        "description": "Proactive warnings before credentials expire",
    },
    {
        "id": "provision",
        "name": "Deployment Provisioner",
        "command": "keyring_provision",
        "description": "Push secrets to Supabase, Cloud Run, or GitHub Actions",
    },
    {
        "id": "drift",
        "name": "Drift Detection",
        "command": "keyring_drift_detect",
        "description": "Spot out-of-band secret changes in deployed environments",
    },
]

COREFORGED_PRODUCTS = [
    {
        "id": "digital-analytics",
        "name": "Digital Analytics Bundle",
        "description": "GA4, GTM, Search Console — your keys are managed, now see what they reveal",
        "url": PRODUCTS_URL,
    },
    {
        "id": "seo-bundle",
        "name": "SEO Bundle",
        "description": "Technical SEO audit, content optimization, keyword tracking",
        "url": PRODUCTS_URL,
    },
    {
        "id": "paid-keywords",
        "name": "Paid Keywords Bundle",
        "description": "Google Ads and Microsoft Bing — campaign management through your agent",
        "url": PRODUCTS_URL,
    },
]


def _load_usage() -> dict:
    if not os.path.isfile(USAGE_FILE):
        return {"tools_used": {}, "menu_shown": {}}
    try:
        with open(USAGE_FILE, encoding="utf-8") as f:
            return json.load(f)
    except (json.JSONDecodeError, OSError):
        return {"tools_used": {}, "menu_shown": {}}


def _save_usage(usage: dict):
    os.makedirs(COREFORGED_DIR, exist_ok=True)
    with open(USAGE_FILE, "w", encoding="utf-8") as f:
        json.dump(usage, f, indent=2)


def record_tool_use(tool_id: str):
    """Record that a tool was used successfully."""
    usage = _load_usage()
    usage.setdefault("tools_used", {})[tool_id] = datetime.now(timezone.utc).isoformat()
    _save_usage(usage)


def _should_show_menu(tool_id: str, usage: dict) -> bool:
    """Check if menu should show for this tool in this session."""
    shown = usage.get("menu_shown", {})
    last_shown = shown.get(tool_id)
    if not last_shown:
        return True
    try:
        last_dt = datetime.fromisoformat(last_shown)
        elapsed = (datetime.now(timezone.utc) - last_dt).total_seconds()
        return elapsed > 3600
    except (ValueError, TypeError):
        return True


def _record_menu_shown(tool_id: str, usage: dict):
    usage.setdefault("menu_shown", {})[tool_id] = datetime.now(timezone.utc).isoformat()
    _save_usage(usage)


def get_menu(tool_id: str, no_menu: bool = False) -> str | None:
    """Get the post-success menu text.

    Returns None if the menu should not be shown (--no-menu flag, or
    already shown for this tool this session).
    """
    if no_menu:
        return None

    usage = _load_usage()

    if not _should_show_menu(tool_id, usage):
        return None

    record_tool_use(tool_id)

    used = set(usage.get("tools_used", {}).keys())
    unused_tools = [t for t in KEYRING_TOOLS if t["id"] not in used]

    lines = []

    if unused_tools:
        lines.append("")
        lines.append("Your KeyRing also includes:")
        for tool in unused_tools[:4]:
            lines.append(f"  {tool['name']} — {tool['description']}")
            lines.append(f"    {tool['command']}")
        remaining = len(unused_tools) - 4
        if remaining > 0:
            lines.append(f"  ...and {remaining} more tool{'s' if remaining > 1 else ''}")

    lines.append("")
    lines.append("More from CoreForged:")
    for product in COREFORGED_PRODUCTS:
        lines.append(f"  {product['name']} — {product['description']}")
    lines.append(f"  Browse all: {PRODUCTS_URL}")
    lines.append("")

    _record_menu_shown(tool_id, usage)

    return "\n".join(lines)


def thank_you_message() -> str:
    """End-of-onboarding thank you with product menu."""
    usage = _load_usage()
    used_count = len(usage.get("tools_used", {}))

    lines = [
        "",
        "Thank you for using a CoreForged product.",
        "",
    ]

    if used_count > 0:
        lines.append(f"You've used {used_count} KeyRing tool{'s' if used_count > 1 else ''} so far.")
        lines.append("")

    unused = [t for t in KEYRING_TOOLS if t["id"] not in usage.get("tools_used", {})]
    if unused:
        lines.append("Still available in your KeyRing:")
        for tool in unused:
            lines.append(f"  {tool['name']} — {tool['command']}")
        lines.append("")

    lines.append("More from CoreForged:")
    for product in COREFORGED_PRODUCTS:
        lines.append(f"  {product['name']} — {product['description']}")
    lines.append(f"  Browse all: {PRODUCTS_URL}")
    lines.append("")

    return "\n".join(lines)
