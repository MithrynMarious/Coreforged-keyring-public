# AGENTS.md — CoreforgedMCP

> **This is the product repo.** It contains the gateway engine, plugin discovery
> system, KeyRing (bundled), and the plugin template.
>
> This repo uses `plugin.json` manifest discovery (`~/.coreforged/plugins/`).
> Plugins are loaded dynamically — no hardcoded paths.

## Architecture

```
pip install coreforged-mcp
coreforged-mcp init        → adds entry to .mcp.json
coreforged-mcp run         → starts gateway

Gateway discovers plugins from:
  1. src/coreforged_mcp/plugins/   (bundled — KeyRing)
  2. ~/.coreforged/plugins/        (user-installed — paid plugins, custom plugins)

Plugin = directory with plugin.json + a server module holding the FastMCP instance (server.py, or the file
plugin.json's "module" names: the KeyRing's is cfkr_server.py)
Directories starting with _ are excluded from discovery (_template is safe)
When both folders hold a copy of one plugin, the installed copy docks whatever the versions say, so a zip an owner
installed keeps running with its upgrade notice (cfmcp_plugin_copy.dock_copy, DEC-001). `coreforged-mcp setup --plugin`
runs the setup of the copy with the higher plugin.json version instead (cfmcp_plugin_copy.choose_copy, DEC-010: the
Kenneth Lines ruled it for setup only, 2026-10-06); equal versions use the installed copy and a version that can't be read
counts as older. The KeyRing is always the bundled one, at both.
```

## Plugin Types

| Type | How | Best For |
|------|-----|----------|
| **Native** | Python module imported in-process via `importlib` | Python tools, zero overhead |
| **Proxy** | External MCP server spawned as subprocess, JSON-RPC bridge | Node.js, Go, Rust servers |

## Key Files

| File | What |
|------|------|
| `src/coreforged_mcp/__init__.py` | The gateway's version, and `RENAMED`, the table that keeps the modules' old names importing |
| `src/coreforged_mcp/cfmcp_gateway.py` | Gateway engine — plugin discovery, loading, docking |
| `src/coreforged_mcp/cfmcp_cli.py` | CLI — run, status, init, install-plugin |
| `src/coreforged_mcp/cfmcp_plugin_copy.py` | Which copy of a plugin each door uses when a bundled and an installed one meet: docking asks `dock_copy`, `setup --plugin` asks `choose_copy` (DEC-010), and the sentences each says |
| `src/coreforged_mcp/cfmcp_identity.py` | Identity shards — claim, unclaim, `identity.json` |
| `src/coreforged_mcp/cfmcp_consolidate.py` | Credential discovery and consolidation onto the ring |
| `src/coreforged_mcp/cfmcp_guidebook_decode.py` | The guidebook decoder — `decode`, and the in-place decrypt `claim` runs |
| `src/coreforged_mcp/cfmcp_rotate.py` | Master key rotation |
| `src/coreforged_mcp/cfmcp_loadouts.json` | Starter loadout profiles (a buyer's own `~/.coreforged/loadouts.json` keeps its name and replaces a profile of the same name) |
| `src/coreforged_mcp/plugins/keyring/` | KeyRing plugin (bundled default) |
| `src/coreforged_mcp/plugins/keyring/cfkr_server.py` | The KeyRing's MCP server (plugin.json's `"module"`) |
| `src/coreforged_mcp/plugins/keyring/cfkr_crypto.py` | The encrypted store and its one writer, `update_store` |
| `src/coreforged_mcp/plugins/keyring/cfkr_intake.py` | The commands `keyring add` and `keyring remove` |
| `src/coreforged_mcp/plugins/keyring/cfkr_remove.py` | The removal itself, shared by `keyring remove` and the `keyring_remove_secret` tool |
| `src/coreforged_mcp/plugins/keyring/cfkr_old_names.py` | The loader that keeps the old module names importing, for the KeyRing and the gateway |
| `src/coreforged_mcp/plugins/_template/` | Plugin template for developers |
| `pyproject.toml` | Package config — `pip install coreforged-mcp` |

Every module in the gateway starts with `cfmcp_` and every file in the KeyRing with `cfkr_` (DEC-004). `plugin.json`,
`__init__.py`, the package `coreforged_mcp`, the `coreforged-mcp` command and the plugin's own name, `keyring`, keep their
names, and so do the files on a buyer's machine (`~/.coreforged/keyring/.secrets.json`, `secret_manifest.json`,
`permissions.json`, `~/.coreforged/loadouts.json`). A new file takes its product's prefix. The names before the rename
still import, and each reaches the renamed module itself, never a second copy: `RENAMED` in `__init__.py` for the gateway's
and `cfkr_old_names.RENAMED` for the KeyRing's.

## Product Manifest — KeyRing (Bundled)

KeyRing ships with four layers. See `INTENT.md` for the product model.

### Kernel (install it, it works)
| Deliverable | Status |
|-------------|--------|
| Core modules (cfkr_server.py, cfkr_crypto.py, cfkr_allowlist.py, cfkr_agent_identity.py) | Ships |
| Plugin manifest (plugin.json) | Ships |
| CLI commands (scan, consolidate, claim, status) | Ships |
| Fernet encryption at rest (cfkr_crypto.py) | Ships |
| Domain allowlist (cfkr_allowlist.py) | Ships |
| Identity verification (cfmcp_identity.py, cfkr_agent_identity.py) | Ships |
| Test suite (20+ cases) | Ships |

### Tools (progressive discovery)
| Tool | What It Does |
|------|-------------|
| **Sweeper** (`cfmcp_consolidate.py`) | Scans disk for scattered API keys — 50+ classifiers |
| **Health check** (`coreforged-mcp health`) | Expired, stale, expiring-soon, coverage gaps |
| **Key rotation** (`coreforged-mcp rotate-key`) | Rotate master encryption key with backup |
| **Migration** (`migrate_to_encrypted`) | Upgrade plaintext store to encrypted |
| **Expiration tracking** (`keyring_expiration_check`) | Proactive expiry warnings |
| **Provisioner** (`provisioner.py`) | Push secrets to deployment targets (Supabase, Cloud Run, GitHub Actions) |

### Intelligence (the gUIdebook)
| Content | Location |
|---------|----------|
| Setup guide (encrypted for each buyer) | Ships in the KeyRing kit from coreforged.com, not in this copy |
| Quick reference card | `guides/keyring/QUICK_REFERENCE.md` |
| Decision trees (GCP vs GitHub vs standalone) | `guides/keyring/AGENT_INSTRUCTIONS.md` |
| Recommended paths beyond KeyRing | Embedded in gUIdebook |
| Troubleshooting | README troubleshooting table |

### Experience (onboarding through thank-you)
| Deliverable | Status |
|-------------|--------|
| AGENTS.md (this file) | Ships |
| INTENT.md (product intent) | Ships |
| Welcome / first-run banner | Ships |
| MCP server welcome announcement | Ships |
| Onboarding project (7-step AFM for agents) | Ships |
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

## KeyRing store format

- The store's envelope carries `"v"` (`cfkr_crypto.STORE_VERSION`). An envelope without `v` is v1. A KeyRing that meets a `v` it doesn't know refuses to read or replace the store and says to update the gateway; it never calls that a lost key.
- **No store format other than v1 ships until a release that carries S-06's version check and lock (EPIC-UPGRADEPATH-265) has circulated.** Gateways released before it (through 1.2.0) ignore `v` and take no lock. One of them opens a newer envelope whose payload it can read and writes it back as v1, and one that can't read the payload reports a lost master key. Nothing in a later release reaches those copies, and no code or test enforces the wait, so it is a rule: before a format change is proposed, check that the gateways still in use read `v`.
- The envelope's marker, `__coreforged_encrypted__`, never changes. The version check reads only an envelope that carries it, and a file without it is read as a plaintext store and rewritten as v1.
- A rolled-back gateway reads `~/.coreforged/keyring/.secrets.json` and no other file (a bare plugin install reads the copy beside the code until the user's copy exists, and `KEYRING_SECRET_STORE` overrides both). So "keep the previous encrypted file beside the new one" means this: a format change leaves a file at that path that the gateway being rolled back to can open, and writes the new format to a file with another name. A copy kept anywhere else helps no rolled-back gateway.
- Plaintext is never kept.

## Constraints

- Plugins must gate `mcp.run()` behind `if __name__ == "__main__"`
- Plugin tool names must be globally unique — collisions are silently skipped
- `load_gateway()` runs at import time — plugin init must be synchronous
- **DC-1:** No secret value may appear in tool results, conversation context, or logs
