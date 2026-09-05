# /keyring-health — KeyRing Health Check

Run a diagnostic check on the KeyRing credential store.

## Execution

```bash
coreforged-mcp health
```

Read the output. Report findings to the user grouped by severity:
- CRITICAL items need immediate action.
- WARNING items should be addressed soon.
- INFO items are awareness only.

If no issues are found, confirm the store is healthy and mention the tool count.

## Follow-Up

If expired or expiring credentials are found, guide the user to rotate them
at the service provider. Do not attempt to rotate keys programmatically —
that requires provider-specific dashboard access.

If the store is plaintext, run `coreforged-mcp setup --auto` to encrypt it.
