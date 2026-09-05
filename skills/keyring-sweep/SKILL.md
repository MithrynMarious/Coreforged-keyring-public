# /keyring-sweep — Credential Discovery

Scan the filesystem for scattered API keys and credentials, then optionally
consolidate them onto the KeyRing.

## Execution

### Discovery (read-only)
```bash
coreforged-mcp scan
```

### Discovery + Load
```bash
coreforged-mcp consolidate
```

Review the scan results with the user before consolidating. The sweeper finds
credentials in .env files, JSON configs, and text files. It classifies by
service name and reports locations — never the key values (DC-1).

## Key Rules

- Never print, log, or hold secret values in context.
- Report findings by service name and file count only.
- Ask the user before consolidating — some credentials may be test keys
  or belong to other projects.
- If conflicts are found (same key name, different values in different files),
  surface the conflict and let the user decide which to keep.
