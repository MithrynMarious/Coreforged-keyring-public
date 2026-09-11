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

## Product Manifest — KeyRing (Bundled)

KeyRing ships with four layers. See `INTENT.md` for the product model.

### Kernel (install it, it works)
| Deliverable | Status |
|-------------|--------|
| Core modules (server.py, crypto.py, allowlist.py, agent_identity.py) | Ships |
| Plugin manifest (plugin.json) | Ships |
| CLI commands (scan, consolidate, claim, status) | Ships |
| Fernet encryption at rest (crypto.py) | Ships |
| Domain allowlist (allowlist.py) | Ships |
| Identity verification (identity.py, agent_identity.py) | Ships |
| Test suite (20+ cases) | Ships |

### Tools (progressive discovery)
| Tool | What It Does |
|------|-------------|
| **Sweeper** (`consolidate.py`) | Scans disk for scattered API keys — 50+ classifiers |
| **Health check** (`coreforged-mcp health`) | Expired, stale, expiring-soon, coverage gaps |
| **Key rotation** (`coreforged-mcp rotate-key`) | Rotate master encryption key with backup |
| **Migration** (`migrate_to_encrypted`) | Upgrade plaintext store to encrypted |
| **Expiration tracking** (`keyring_expiration_check`) | Proactive expiry warnings |
| **Provisioner** (`provisioner.py`) | Push secrets to deployment targets (Supabase, Cloud Run, GitHub Actions) |

### Intelligence (the gUIdebook)
| Content | Location |
|---------|----------|
| Setup guide (encrypted, shard-gated) | `guides/keyring/GUIDE.md` |
| Quick reference card | `guides/keyring/QUICK_REFERENCE.md` |
| Decision trees (GCP vs GitHub vs standalone) | `guides/keyring/AGENT_INSTRUCTIONS.md` |
| Recommended paths beyond KeyRing | Embedded in gUIdebook |
| Troubleshooting | README troubleshooting table |

### Experience (onboarding through thank-you)
| Deliverable | Status |
|-------------|--------|
| AGENTS.md (this file) | Ships |
| INTENT.md (product intent) | Ships |
| Welcome / first-run banner (Sierra-style) | Ships |
| MCP server welcome announcement | Ships |
| Onboarding project (7-step AFM for agents) | Ships |
| Menu system (re-triggered on tool success) | Ships |
| Activation celebration (website) | Ships |

## Getting Started (Agent Workflow)

When setting up KeyRing for a new user or testing the product:

1. **Run setup:** `coreforged-mcp setup` — creates directory structure, wires MCP config
2. **Open welcome.html** — the product welcome page explains what KeyRing does and guides first steps
3. **Run first scan:** `coreforged-mcp scan` — discovers existing credentials on the system
4. **Consolidate:** `coreforged-mcp consolidate` — loads discovered credentials onto the ring
5. **Generate dashboard:** `coreforged-mcp dashboard` — creates a personalized dashboard HTML
6. **Present dashboard** — open `~/.coreforged/keyring-dashboard.html` in the browser BEFORE presenting results to the user

**Important:** Always refresh the dashboard (`coreforged-mcp dashboard`) before presenting it to ensure it reflects the current ring state. The shipped dashboard is intentionally blank — it contains no keys until the user generates their own.

## Testing & Verification

After setup or any ring modification:

1. Run `coreforged-mcp status` — verify the gateway sees the keyring plugin
2. Run `coreforged-mcp health` — check for expired, stale, or missing credentials
3. Run `coreforged-mcp dashboard` — regenerate the visual dashboard
4. Open the generated `keyring-dashboard.html` to verify key counts and categories
5. Verify `coreforged-mcp scan` finds no un-consolidated credentials

**Do not present the shipped `keyring-dashboard.html` from the product zip directly** — it ships empty by design. Always generate a fresh copy with `coreforged-mcp dashboard` first.

## Constraints

- Plugins must gate `mcp.run()` behind `if __name__ == "__main__"`
- Plugin tool names must be globally unique — collisions are silently skipped
- `load_gateway()` runs at import time — plugin init must be synchronous
- No City-specific imports — this repo must work for anyone who `pip install`s it
- **DC-1:** No secret value may appear in tool results, conversation context, or logs
