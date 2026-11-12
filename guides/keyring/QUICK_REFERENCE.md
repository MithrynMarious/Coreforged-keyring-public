# KeyRing Quick Reference

## Install

```bash
pip install coreforged-mcp
coreforged-mcp init          # wire to .mcp.json in current directory
coreforged-mcp setup --auto  # or: full setup (dirs + MCP config + first key)
```

## CLI Commands

| Command | What It Does |
|---------|-------------|
| `coreforged-mcp run` | Start the gateway |
| `coreforged-mcp status` | Show plugins, identity, loadouts |
| `coreforged-mcp init` | Add gateway to `.mcp.json` |
| `coreforged-mcp setup [--auto]` | Guided first-time setup |
| `coreforged-mcp scan [--dir DIR]` | Find credentials on your system |
| `coreforged-mcp consolidate [--dir DIR]` | Scan + load onto KeyRing |
| `coreforged-mcp health` | Secret health dashboard |
| `coreforged-mcp rotate-key [--dry-run]` | Rotate master encryption key |
| `coreforged-mcp claim <activation_code>` | Claim an Activation code |
| `coreforged-mcp keyring bind [--custom] SECRET HOST [HOST ...]` | Bind a secret to the hosts you name; add `--custom` for a service KeyRing does not know |
| `coreforged-mcp keyring unbind SECRET [HOST ...]` | Remove the hosts you name from a secret's binding; name none to clear it |
| `coreforged-mcp allow-domain <domain>` | Add a domain to `allowed_domains.json`. No request reads that file |
| `coreforged-mcp remove-domain <domain>` | Remove a domain from `allowed_domains.json`. No request reads that file |
| `coreforged-mcp list-domains` | Show the built-in domains and the ones in `allowed_domains.json`. No request reads either |
| `python -m coreforged_mcp.plugins.keyring.intake add NAME --from-file PATH --grant CALLER` | Put a key on the ring from a file and grant it to a caller (value never printed) |

## Key Paths

| What | Where |
|------|-------|
| Config directory | `~/.coreforged/` |
| Encrypted secrets | `~/.coreforged/keyring/.secrets.json` |
| Master key (BACK THIS UP) | `~/.coreforged/keyring/.master_key` |
| Domain list (no request reads it) | `~/.coreforged/keyring/allowed_domains.json` |
| Host bindings | `~/.coreforged/keyring/secret_manifest.json` |
| Checkout ledger | `~/.coreforged/keyring/checkout_ledger.jsonl` |
| Your CLI adapters | `~/.coreforged/keyring/cli_adapters/*.json` |
| Identity | `~/.coreforged/identity.json` |
| MCP config (Claude Code) | `.mcp.json` (project root) |
| MCP config (Claude Desktop, Win) | `%APPDATA%\Claude\claude_desktop_config.json` |
| MCP config (Claude Desktop, Mac) | `~/Library/Application Support/Claude/claude_desktop_config.json` |

## MCP Config Entry

```json
{
  "mcpServers": {
    "coreforged": {
      "command": "coreforged-mcp",
      "args": ["run"]
    }
  }
}
```

## Secrets File Format (before encryption)

```json
{
  "openai-api-key": {
    "value": "sk-...",
    "service": "openai",
    "description": "OpenAI API key"
  },
  "github-pat": {
    "value": "ghp_...",
    "service": "github",
    "description": "GitHub personal access token"
  }
}
```

First read auto-encrypts with Fernet. After that, the file is opaque.

## Agent MCP Tools

| Tool | What It Does |
|------|-------------|
| `keyring_list_available` | See secret names + descriptions (never values) |
| `keyring_authenticated_request` | Make API call with a managed credential |
| `keyring_run_cli` | Run a CLI tool with a managed credential in its environment ([RUN_CLI.md](RUN_CLI.md)) |
| `keyring_checkout_history` | Review audit trail |
| `keyring_agent_affinity` | Analyze agent-service usage patterns |
| `keyring_expiration_check` | Check for expiring credentials |

## Supported Services (40+)

**AI/ML:** OpenAI, Anthropic, Google AI, HuggingFace, Cohere, Groq, DeepSeek, Mistral, Replicate, ElevenLabs, Deepgram

**Cloud:** AWS, Azure, GCP, Cloudflare, Vercel, Netlify, Heroku, Fly.io, Railway, Render

**Comms:** Slack, Discord, Telegram, Twilio, SendGrid, Resend, AgentMail

**Data:** Supabase, Firebase, PostgreSQL, MongoDB, Redis, Pinecone, Typesense, Airtable

**Dev:** GitHub, Linear, Sentry, Datadog, Docker, npm, PyPI

**Payment:** Stripe, Polar

Generic adapter handles unlisted services (bearer, header, basic, query auth).

Google Ads has its own shape: `service="google-ads"` with `secret_name="cf-gads-refresh-token"`.
The KeyRing sends only three read-only requests, mints the bearer, and fills `{customer_id}`
and `{login_customer_id}` from the ring ([AGENT_INSTRUCTIONS.md](AGENT_INSTRUCTIONS.md#google-ads-api-calls)).

GA4, Search Console and PageSpeed for the Digital Analytics Manager have theirs:
`service="ga4"` with `cf-ga4-credentials`, `service="search-console"` with `cf-gsc-credentials`
(or `cf-ga4-credentials`), and `service="pagespeed"` with `cf-pagespeed-api-key`. The KeyRing
sends only five read-only requests, mints a read-only bearer from the service account's key,
and adds the PageSpeed key itself ([AGENT_INSTRUCTIONS.md](AGENT_INSTRUCTIONS.md#ga4-search-console-and-pagespeed-calls)).
