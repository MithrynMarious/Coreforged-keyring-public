# Changelog

All notable changes to `coreforged-mcp` are recorded here. This project follows
semantic versioning.

## [1.1.0] — 2026-09-23 (release candidate)

Security release for the KeyRing plugin (KEYRING-220 S-64 + S-65). It closes the
request-path holes reported against the shipped keyring and binds every secret to
its host and its caller. **Upgrade is recommended for all installs.** Keyring
plugin version: 0.1.0 → 0.2.0.

### Security — where a secret can go (S-65)

- **A registered service now ignores a caller's `base_url`.** GitHub, Stripe,
  OpenAI, Anthropic, GA4, AgentMail, Polar, Linear and the other known services
  always use their own API host. Previously any caller could redirect a known
  service's request — and its credential — to an arbitrary URL.
- **Per-secret host binding.** A secret used on the generic (custom) path may be
  sent only to a host in its manifest `hosts` list (exact, or a single leading
  `*.` wildcard). A secret with no binding cannot be sent to a caller-chosen host.
  This replaces the previous global domain allowlist, under which any listed
  domain accepted any secret — including hosts where anyone can stand up an
  endpoint that reads request headers.
- **SSRF hardening.** The destination host is resolved and any private, loopback,
  link-local, reserved or metadata (169.254.169.254) address is refused. The check
  now resolves DNS rather than only matching literal private IPs.

### Security — who is asking (S-65)

- **Launch-bound caller identity.** The caller is set by the launch configuration
  (`COREFORGED_CALLER`, else `KEYRING_DEFAULT_CALLER`, else `default` with no
  grants), never by a tool argument. A `agent_id` / `did` / `agentmail_inbox`
  passed to a tool may only *agree* with the launch identity; a mismatch is refused
  and logged. Previously a bare `agent_id`/`agentmail_inbox` was taken at face value.
- AgentMail verification (when used) is exact and case-insensitive.

### Security — private keys (S-64, widened)

- **Private-key material never leaves on a caller path.** Any PEM `PRIVATE KEY`
  block, or JSON with a `private_key` field, is refused on the generic path and on
  any plain-bearer service; only a token-minting service (e.g. GA4) may use it,
  against its own host.
- **Signing keys never leave.** A secret whose manifest service is `git-signing`
  is refused on every request path. (The git-commit-signing *toolchain* itself
  remains in the internal City build; the product carries only the refusal.)

### Security — round-2 hardening (S-65 r2, independent Judge review)

- **Redirects no longer carry credentials.** Every outbound call routes through one
  no-follow opener (`safe_http`); a 3xx is returned as data, so a redirect from a
  bound host cannot forward the credential to an unseen host, including a private or
  metadata address.
- **Private-key material is refused on every path.** This product ships no
  token-minting adapter, so a service-account JSON or PEM key is never sent — the
  exemption is keyed on a dispatched minting adapter, of which there is none. This
  also stops the GA4 path from sending a raw service-account JSON as a Bearer token.
- **Host bindings are exact or a single `*.` wildcard**, not a suffix match:
  `example.com` no longer authorises `sub.example.com`.
- **The S-28 self-bootstrap is removed** from identity resolution: a claimed inbox is
  never verified with the keyring's own stored AgentMail key.
- SSRF unwraps IPv4-mapped IPv6 (`::ffff:127.0.0.1`) and fails closed on a DNS error.

### Security — round-3 hardening (S-65 r3, final Judge review)

- **Broader private-key detection.** PEM matching is case-insensitive and tolerant of
  extra whitespace, and covers `PGP PRIVATE KEY BLOCK`. JSON is decoded (BOM-stripped,
  unicode escapes resolved) and walked recursively for a `private_key` field (any case,
  `-`/`_`), a nested one, or a JWK private component (`kty` + `d`).
- **No secret in error text.** A failed request returns and logs only the exception
  class name; `str(e)` — which can echo a URL carrying a query-string secret, or a header
  value — is never surfaced. A multi-line secret that makes the HTTP client raise is
  caught the same way.
- **Endpoint and service validation.** An `endpoint` containing whitespace or control
  characters, which could smuggle a secret into a URL-parse error, is refused. The
  `service` name is likewise constrained.
- **https-only on the caller-directed path.** A custom secret's `base_url` must use
  `https`; an `http://` destination is refused. A malformed `base_url` is refused and
  ledgered rather than raising.
- **CGNAT and metadata ranges blocked.** SSRF now refuses anything that is not a global
  address, covering `100.64.0.0/10` (CGNAT/Tailscale, e.g. Alibaba's `100.100.100.200`)
  and the benchmarking/documentation ranges. An over-long DNS label fails closed.
- **A custom secret is refused a wildcard binding at send time**, not only in the CLI, so
  a hand-edited manifest cannot re-open the any-tenant hole.
- **`keyring_list_available` derives identity from the launch caller**, not the `agent_id`
  argument; passing `agent_id="_admin"` no longer enumerates every secret.

### Added

- **`hostbind_cli`** — a binding CLI so operators no longer hand-edit the manifest:
  `python -m coreforged_mcp.plugins.keyring.hostbind_cli bind <secret> <host> [--custom]`.
  It refuses a wildcard host on a custom secret, and it edits the manifest the server
  reads (see Fixed).

### Fixed (S-65 r4)

- **`hostbind_cli` edits the manifest the server reads.** The server reads
  `~/.coreforged/keyring/secret_manifest.json` first (where `consolidate` writes) and falls
  back to the plugin directory; the CLI always edited the plugin-directory copy, so on a
  consolidated install a `bind` changed a file the server ignored. Both now resolve the
  path through one shared function (`keyring_paths`).
- **The `auth_header` name no longer leaks into the query string.** With
  `auth_type="header"`, the header name was popped only after the URL was built, so it
  was also sent as a query parameter. It is now removed first.

### Changed

- Every refusal writes a `denied` line to the checkout ledger with a reason; no
  secret value appears in any message, log or ledger line (DC-1).

### Upgrade notes

1. Set `COREFORGED_CALLER` in each launcher that is not the default install; a
   customer install with no grants defaults to `default` and needs a
   `permissions.json` principal to use secrets.
2. Add a `hosts` binding to any secret used on a caller-directed path (a custom
   service, or supabase/discord) with the shipped CLI — do not hand-edit the manifest:
   `python -m coreforged_mcp.plugins.keyring.hostbind_cli bind <secret> <host> [--custom]`.
   Bind to the **exact** host, never a wildcard, for a custom secret. Unbound secrets are
   refused on those paths.
3. Stop passing `base_url` to override a known service; use a custom, bound secret
   for a genuinely different host. A caller-directed `base_url` must be `https`.
4. Route GA4 service-account / OAuth JSON through `service="ga4"`, not the generic
   path.
5. Keep `endpoint` and `service` clean: no whitespace or control characters in the
   endpoint, and a `service` name of lowercase letters, digits, `-` or `_`.

### Notes

- 1.0.0 was tagged in the working tree but never published to PyPI (latest
  published: 0.1.7). Publishing 1.1.0 is the maintainer's decision.
- The separate `keyring-coreforged` package under `products/keyring/` (0.1.0) was
  **not** updated; it predates these fixes and is recommended for retirement in
  favour of this bundled plugin. See the divergence report.

## [1.0.0] — unpublished

- KeyRing docs, access logging, and adversarial-review fixes (S-52/S-60/S-61/S-62/S-63).

## [0.1.7] and earlier

- Guidebook crypto fix, staging area, initial gateway + plugin system, keyring
  plugin, digital-analytics plugin. Published to PyPI.
