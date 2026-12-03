"""The one version source. Read plugin.json once; every tool that reports or
stamps a version imports PLUGIN_VERSION (or calls get_version()) from here —
never a hand-typed literal that can go stale the moment plugin.json moves on."""
import json
from pathlib import Path

_PLUGIN_JSON = Path(__file__).parent / "plugin.json"


def get_version() -> str:
    """Re-reads plugin.json every call (cheap, small file) so a hot-reloaded
    plugin or a version bump between calls is never stale."""
    try:
        return json.loads(_PLUGIN_JSON.read_text(encoding="utf-8"))["version"]
    except (FileNotFoundError, KeyError, json.JSONDecodeError):
        return "unknown"


PLUGIN_VERSION = get_version()
