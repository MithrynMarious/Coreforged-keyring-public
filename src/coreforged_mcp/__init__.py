"""CoreforgedMCP — one MCP server to dock them all."""
import os as _os

# debt: the gateway's old names use the KeyRing's loader, so importing this package imports the KeyRing's package | revisit: when the KeyRing becomes its own package, which moves the loader somewhere both can import
from .plugins.keyring import cfkr_old_names as _old_names

__version__ = "1.2.0"

# Each top-level module's name before it took the cfmcp_ prefix (EPIC-UPGRADEPATH-265 S-15, DEC-004), and the name that
# replaced it. Code written against the old names keeps working (Invariant 2): `import coreforged_mcp.gateway`,
# `from coreforged_mcp.gateway import gateway`, `from coreforged_mcp import gateway`, `python -m coreforged_mcp.gateway`, and
# the console script an earlier release wrote, which names coreforged_mcp.cli:main. Each reaches the renamed module itself,
# never a second copy of it, and nothing is imported until a name is asked for. The same loader as the KeyRing's answers
# (plugins/keyring/cfkr_old_names.py). Only a name that existed at ea37cc9, the layout S-15 renamed from, belongs here: an
# alias for a name that never existed is a way in nobody asked for (tests/test_up265_s15_cfmcp_prefix.py holds the table to
# it). __init__.py and the plugins folder kept their names, and so did the package.
RENAMED = {
    "cli": "cfmcp_cli",
    "consolidate": "cfmcp_consolidate",
    "gateway": "cfmcp_gateway",
    "guidebook_decode": "cfmcp_guidebook_decode",
    "health": "cfmcp_health",
    "identity": "cfmcp_identity",
    "licensing": "cfmcp_licensing",
    "menu": "cfmcp_menu",
    "rotate": "cfmcp_rotate",
    "setup_wizard": "cfmcp_setup_wizard",
    "welcome": "cfmcp_welcome",
}

_old_names.install(__name__, _os.path.dirname(_os.path.abspath(__file__)), RENAMED)
