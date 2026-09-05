# /keyring-rotate — Master Key Rotation

Rotate the KeyRing master encryption key. This re-encrypts all secrets with a
new key and backs up the old key automatically.

## Execution

### Dry run (show what would happen)
```bash
coreforged-mcp rotate-key --dry-run
```

### Rotate
```bash
coreforged-mcp rotate-key
```

## Pre-Flight

1. Confirm the user wants to rotate (this is a security operation).
2. Run a dry run first to confirm the store is readable.
3. Note the backup locations after rotation.

## Post-Rotation

1. Verify the store is healthy: `coreforged-mcp health`
2. Tell the user where the backup key is stored.
3. Remind them: old backups can be securely deleted after confirming
   the new key works.

## This Does NOT Rotate Individual API Keys

Master key rotation re-encrypts the store. Individual API keys (GitHub PAT,
Stripe secret key, etc.) must be rotated at their service provider's dashboard
and then re-consolidated with `coreforged-mcp consolidate`.
