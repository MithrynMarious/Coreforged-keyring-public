# KeyRing Tool-Specific Guides

> Deep-dive on each KeyRing tool. For agents that need to understand what a tool
> does before recommending it to the user.

## Credential Sweeper (`coreforged-mcp scan` / `consolidate`)

**What it does:** Walks directory trees looking for scattered API keys, tokens, and
service account files. Reports what it finds by service name and file location —
never the key values.

**When to use:** First-time setup, after adding new projects, or when the user says
"I know I have a key somewhere."

**How it works:**
1. Scans `~/`, `~/projects/`, and common dev directories by default.
2. Parses `.env` files (KEY=VALUE pairs), JSON configs (client_secret, apiKey fields),
   and text files matching credential patterns.
3. 50+ classifiers match keys to services (GitHub `ghp_`, OpenAI `sk-`, Stripe `sk_live_`).
4. Deduplicates across locations — the same key in `.env` and `.env.production` counts once.
5. Detects conflicts — the same key name with different values in different files.

**`scan` vs `consolidate`:**
- `scan` reports what it finds. Read-only.
- `consolidate` reports AND loads findings onto the KeyRing. Creates/updates `.secrets.json`
  and `secret_manifest.json`.

**Flags:**
- `--dir PATH` — add specific directories to scan (repeatable).
- `--verbose` — show files as they're scanned.
- `--dry-run` (consolidate only) — show what would change without writing.
- `--force` (consolidate only) — when the same key name has different values in
  different files, use the first one found instead of flagging a conflict.

---

## Health Check (`coreforged-mcp health`)

**What it does:** Runs six diagnostic checks on your KeyRing and reports status.

**Checks performed:**
1. **Store exists** — is there a `.secrets.json` file?
2. **Encryption** — is the store encrypted or plaintext?
3. **Master key** — is the `.master_key` present?
4. **Integrity** — can the store decrypt without errors?
5. **Expirations** — are any credentials expired or expiring soon?
6. **Staleness** — are any credentials unused for 90+ days?
7. **Coverage** — do manifest entries match the actual store?

**Severity levels:**
- `!!` CRITICAL — requires immediate action (expired key, missing master key, plaintext store).
- `!` WARNING — should address soon (expiring key, stale credential, mismatched manifest).
- INFO — informational, no action needed.
- OK — check passed.

**Overall status:**
- HEALTHY — no critical or warning findings.
- WARNING — no critical findings, but warnings exist.
- CRITICAL — at least one critical finding.

---

## Key Rotation (`coreforged-mcp rotate-key`)

**What it does:** Generates a new master encryption key and re-encrypts the entire
secret store with it. Backs up the old key and store automatically.

**What it does NOT do:** Rotate individual API keys at their service providers.
Those must be rotated at the provider (GitHub settings, Stripe dashboard, etc.)
and then re-consolidated.

**Process:**
1. Decrypt the current store with the current master key.
2. Back up the old key and store to `~/.coreforged/keyring/backups/` with timestamps.
3. Generate a new 32-byte Fernet key.
4. Re-encrypt all secrets with the new key.
5. Verify the new store decrypts correctly.
6. If verification fails, roll back to the old key and store automatically.

**Flags:**
- `--dry-run` — show what would happen without actually rotating.

**When to rotate:**
- Routine security hygiene (quarterly recommended).
- After suspected compromise of the master key file.
- Before transferring the KeyRing to a new machine (rotate, transfer, then rotate again).

**Backup management:** Backups accumulate in `~/.coreforged/keyring/backups/`. Each
rotation creates two files: `master_key_TIMESTAMP.bak` and `secrets_TIMESTAMP.bak`.
Old backups can be securely deleted after confirming the new key works.

---

## Expiration Tracking (`keyring_expiration_check`)

**What it does:** MCP tool that checks the manifest for credentials with expiration
dates and reports which ones are expired, expiring soon (7 days), or approaching
expiration (30 days).

**How to set expiration dates:** Add an `"expires"` field to the secret's entry in
`secret_manifest.json`:

```json
{
  "secrets": {
    "github-pat": {
      "description": "GitHub personal access token",
      "service": "github",
      "expires": "2026-12-31"
    }
  }
}
```

**The manifest is metadata, not secrets.** It contains descriptions, service names,
and expiration dates — never the actual key values.

---

## Deployment Provisioner (`keyring_provision`)

**What it does:** Pushes secrets from KeyRing to deployment targets. Currently
supports Supabase, Google Cloud Run, and GitHub Actions.

**How it works:** Reads the local encrypted store, selects the secrets needed for
the target, and pushes them using the target's API (which is itself authenticated
via a KeyRing credential).

**Supported targets:**
- **Supabase** — sets Edge Function secrets via the Management API.
- **Cloud Run** — updates environment variables on Cloud Run services.
- **GitHub Actions** — writes repository secrets via the GitHub API.

---

## Drift Detection (`keyring_drift_detect`)

**What it does:** Compares secrets in KeyRing against deployed environments to
detect out-of-band changes — someone rotated a key in the cloud console but
didn't update KeyRing, or vice versa.

**When to use:** Before deployments, after team changes, or when API calls start
failing unexpectedly (which often means a credential was rotated somewhere).
