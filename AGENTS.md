# AGENTS.md — CoreforgedMCP (PUBLIC PRODUCT)

> **This is the PUBLIC product repo.** It contains the gateway engine, plugin discovery
> system, KeyRing (bundled), and the plugin template. No City-specific code.
>
> The **internal City gateway** lives at `C:/CrystallineCity/claudecode/tools/coreforged-mcp/`.
> That version has hardcoded `PLUGIN_REGISTRY` entries pointing to City plugins (shemot,
> forgemind, harp, finance) and City-specific loadouts (19 profiles with construct/rune
> combos). It is NOT this repo.
>
> **Do not merge these two.** This repo uses `plugin.json` manifest discovery
> (`~/.coreforged/plugins/`). The internal version uses hardcoded paths into
> `claudecode/tools/`. Same architecture, different plugin loading mechanisms.

## Architecture

```
pip install coreforged-mcp
coreforged-mcp init        → adds entry to .mcp.json
coreforged-mcp run         → starts gateway

Gateway discovers plugins from:
  1. src/coreforged_mcp/plugins/   (bundled — KeyRing)
  2. ~/.coreforged/plugins/        (user-installed — paid plugins, custom plugins)

Plugin = directory with plugin.json + server.py (FastMCP instance)
Directories starting with _ are excluded from discovery (_template is safe)
```

## Plugin Types

| Type | How | Best For |
|------|-----|----------|
| **Native** | Python module imported in-process via `importlib` | Python tools, zero overhead |
| **Proxy** | External MCP server spawned as subprocess, JSON-RPC bridge | Node.js, Go, Rust servers |

## Business Model

- **Gateway:** free, open source (MIT), GitHub `coreforged/coreforged-mcp`
- **KeyRing:** bundled, listed price with permanent promo code (lead magnet → CRM capture)
- **Paid plugins:** Digital Analytics, SEO Bundle, Paid Keywords — sold on coreforged.com
  with license keys, installed via `coreforged-mcp install-plugin <zip> --key <LICENSE>`

Marketing strategy and funnel details: `C:/CrystallineCity/business/marketing/AGENTS.md`

## Key Files

| File | What |
|------|------|
| `src/coreforged_mcp/gateway.py` | Gateway engine — plugin discovery, loading, docking |
| `src/coreforged_mcp/cli.py` | CLI — run, status, init, install-plugin |
| `src/coreforged_mcp/loadouts.json` | Starter loadout profiles |
| `src/coreforged_mcp/plugins/keyring/` | KeyRing plugin (bundled default) |
| `src/coreforged_mcp/plugins/_template/` | Plugin template for developers |
| `pyproject.toml` | Package config — `pip install coreforged-mcp` |

## Constraints

- Plugins must gate `mcp.run()` behind `if __name__ == "__main__"`
- Plugin tool names must be globally unique — collisions are silently skipped
- `load_gateway()` runs at import time — plugin init must be synchronous
- No City-specific imports — this repo must work for anyone who `pip install`s it
