"""Sitting script: raise plugin floors to 1.6.0.

Applies test and documentation changes for the floor raise from 1.4.0 to 1.6.0
in both DAM and Paid Media. The code changes (plugin.json, _MIN_GATEWAY, server.py)
are already committed; this script updates the tests and docs that pin the old floor.

Run: python sitting_floor_1_6_0.py
Verify: python -m pytest tests/test_gateway_requires.py tests/test_pmm_gateway_check.py -v
"""
import re
from pathlib import Path

ROOT = Path(__file__).parent

CHANGES = []


def patch(path: Path, old: str, new: str, *, intent: str):
    text = path.read_text(encoding="utf-8")
    if old not in text:
        print(f"  SKIP {path.name}: pattern not found: {old!r}")
        return
    updated = text.replace(old, new, 1)
    if updated == text:
        print(f"  SKIP {path.name}: no change")
        return
    path.write_text(updated, encoding="utf-8")
    CHANGES.append((str(path.relative_to(ROOT)), intent))
    print(f"  OK   {path.name}")


def patch_all(path: Path, old: str, new: str, *, intent: str):
    text = path.read_text(encoding="utf-8")
    updated = text.replace(old, new)
    if updated == text:
        print(f"  SKIP {path.name}: no change")
        return
    count = text.count(old)
    path.write_text(updated, encoding="utf-8")
    CHANGES.append((str(path.relative_to(ROOT)), f"{intent} ({count} occurrences)"))
    print(f"  OK   {path.name} ({count} replacements)")


# ---------------------------------------------------------------------------
# 1. dam_fixtures.py — DAM's floor moves to 1.6.0
# ---------------------------------------------------------------------------
print("\n1. dam_fixtures.py — DAM gateway version")
patch(
    ROOT / "tests" / "dam_fixtures.py",
    'GATEWAY_VERSION = "1.4.0"',
    'GATEWAY_VERSION = "1.6.0"',
    intent="INTENT: code does raise DAM's floor to 1.6.0 because journey.py imports cfmcp_gate at the top; "
           "check expects GATEWAY_VERSION to be the floor the product declares; "
           "spec says the floor goes to 1.6.0 (Magistrate ruling 2026-10-22).",
)

# ---------------------------------------------------------------------------
# 2. test_pmm_gateway_check.py — minimum version, error line, tool set, tool count
# ---------------------------------------------------------------------------
PMM_GW = ROOT / "tests" / "test_pmm_gateway_check.py"

print("\n2. test_pmm_gateway_check.py — version assertion")
patch(
    PMM_GW,
    'assert VERSION == "0.3.0" and MINIMUM == "1.4.0"',
    'assert VERSION == "0.3.0" and MINIMUM == "1.6.0"',
    intent="INTENT: code does declare min_gateway 1.6.0 in plugin.json; "
           "check expects MINIMUM to match plugin.json; "
           "spec says the floor goes to 1.6.0.",
)

print("   test_pmm_gateway_check.py — error line wording")
patch(
    PMM_GW,
    'assert ONE_LINE == ("Paid Media 0.3.0 needs coreforged-mcp 1.4.0 or later. "\n'
    '                            "Update it with: pipx upgrade coreforged-mcp")',
    'assert ONE_LINE == ("Paid Media 0.3.0 needs coreforged-mcp 1.6.0 or later. "\n'
    '                            "Update it with: pipx upgrade coreforged-mcp")',
    intent="INTENT: code does format the GatewayTooOld line from plugin.json's min_gateway; "
           "check expects the line to carry the new floor; "
           "spec says the floor goes to 1.6.0.",
)

print("   test_pmm_gateway_check.py — parametrized versions")
patch(
    PMM_GW,
    '@pytest.mark.parametrize("version", [MINIMUM, "1.4.1", "1.10.0", "2.0.0"])',
    '@pytest.mark.parametrize("version", [MINIMUM, "1.6.1", "1.10.0", "2.0.0"])',
    intent="INTENT: code does refuse gateways below 1.6.0; "
           "check expects the parametrized versions to be at or above the new floor; "
           "spec says the floor goes to 1.6.0. 1.4.1 was below the old floor's successor; "
           "1.6.1 is above the new floor.",
)

print("   test_pmm_gateway_check.py — tool set")
patch(
    PMM_GW,
    '        assert {t.name for t in server.mcp._tool_manager.list_tools()} == {\n'
    '            "pmm_status", "pmm_verify_setup", "pmm_google_ads_request", "pmm_journey_status",\n'
    '            "pmm_journey_discover", "pmm_journey_advance"}',
    '        assert {t.name for t in server.mcp._tool_manager.list_tools()} == {\n'
    '            "pmm_gate_check", "pmm_status", "pmm_verify_setup", "pmm_google_ads_request",\n'
    '            "pmm_journey_status", "pmm_journey_discover", "pmm_journey_advance"}',
    intent="INTENT: code does register pmm_gate_check as a tool; "
           "check expects the tool set to include it; "
           "spec says the gate tool is part of the plugin's registered tools.",
)

print("   test_pmm_gateway_check.py — tool count")
patch(
    PMM_GW,
    'assert gw._plugin_status["paid-media"]["tools"] == 6',
    'assert gw._plugin_status["paid-media"]["tools"] == 7',
    intent="INTENT: code does register 7 tools (6 original + pmm_gate_check); "
           "check expects the count to match; "
           "spec says the gate tool is part of the plugin.",
)

# ---------------------------------------------------------------------------
# 3. test_gateway_requires.py — DAM tool count and docking version
# ---------------------------------------------------------------------------
print("\n3. test_gateway_requires.py — DAM tool count")
patch(
    ROOT / "tests" / "test_gateway_requires.py",
    'assert status[DAM]["tools"] == 16',
    'assert status[DAM]["tools"] == 17',
    intent="INTENT: code does register 17 tools (16 original + dam_gate_check); "
           "check expects the count to match; "
           "spec says the gate tool is part of the plugin.",
)

# ---------------------------------------------------------------------------
# 4. PMM docs — INSTALL.md, AGENTS.md, RefinedWisdom
# ---------------------------------------------------------------------------
PMM_DIR = ROOT / "src" / "coreforged_mcp" / "plugins" / "paid-media"

print("\n4. PMM docs — version pins")
for doc in ("INSTALL.md", "AGENTS.md", "PMM_RefinedWisdom1.md"):
    p = PMM_DIR / doc
    if p.exists():
        patch_all(
            p,
            "coreforged-mcp>=1.4.0",
            "coreforged-mcp>=1.6.0",
            intent=f"INTENT: docs pin the gateway version the product needs; "
                   f"the floor is now 1.6.0.",
        )
        patch_all(
            p,
            "coreforged-mcp 1.4.0",
            "coreforged-mcp 1.6.0",
            intent=f"INTENT: docs name the gateway version; the floor is now 1.6.0.",
        )

# ---------------------------------------------------------------------------
# Summary
# ---------------------------------------------------------------------------
print(f"\n{'=' * 60}")
print(f"Sitting applied {len(CHANGES)} changes:")
for path, intent in CHANGES:
    print(f"  {path}")
    print(f"    {intent}")
