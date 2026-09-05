# Starter Secret Manifests

These are templates. Replace placeholder values with your actual keys, then either:

1. Place the file at `~/.coreforged/keyring/.secrets.json` and run `coreforged-mcp setup --auto` to encrypt it.
2. Or just run `coreforged-mcp consolidate` — the sweeper will find keys in your existing .env files and credential configs automatically.

**Never commit files with real API keys.** These templates use placeholder values (`YOUR_TOKEN_HERE`, etc.) that are safe to keep in version control.

## Available Templates

| File | For | Services |
|------|-----|----------|
| `secrets_starter_web_dev.json` | Web developers | GitHub, Vercel, Supabase, Sentry |
| `secrets_starter_ai_agent.json` | AI agent operators | OpenAI, Anthropic, GitHub, Linear, Slack |
| `secrets_starter_marketing.json` | Marketing / analytics | GA4, Search Console, SendGrid, Stripe, Ahrefs |
