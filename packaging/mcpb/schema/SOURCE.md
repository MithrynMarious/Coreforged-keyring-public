# The MCPB manifest schema, vendored

`mcpb-manifest-v0.4.schema.json` is the MCP Bundle (MCPB) project's manifest schema, version 0.4, copied unchanged. `build.py` checks every `manifest.json` it writes against it.

- **Source:** https://github.com/modelcontextprotocol/mcpb/blob/main/schemas/mcpb-manifest-v0.4.schema.json
- **Fetched:** 2026-10-13, through an untrusted-URL scan (risk LOW).
- **sha256:** `068557824c651d6d49b86ad132adeafe62ca788d918b3e1e2b224bf0f91320fd`
- **Licence:** `LICENSE` beside it. It's the project's own file, https://github.com/modelcontextprotocol/mcpb/blob/main/LICENSE, fetched the same day.
  - The project is moving from the MIT License to Apache-2.0, so the file carries both texts.
  - Each contribution is under one or the other, so the whole file travels with the schema.

**To update it:** fetch the new version the same way and replace the file, then update this note. If the version changes, update `SCHEMA` in `build.py` and the manifest template's `manifest_version`.
