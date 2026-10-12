# KeyRing Agent Instructions — Decision Trees & Troubleshooting

> For AI agents working with KeyRing. Use this to make decisions about credential
> management without asking the user unnecessary questions.

## Decision Tree: First-Time Setup

```
Is CoreforgedMCP installed?
├── No → pip install coreforged-mcp && coreforged-mcp init
└── Yes
    Is ~/.coreforged/ directory present?
    ├── No → coreforged-mcp setup --auto
    └── Yes
        Is the store encrypted?
        ├── No → coreforged-mcp setup --auto (migrates plaintext)
        └── Yes → Ready. Run coreforged-mcp health to verify.
```

## Decision Tree: Adding a New API Key

```
Does the user have the key already?
├── No → Guide them to the service's dashboard to create one.
│        DO NOT generate, guess, or store placeholder keys.
└── Yes
    Is the user providing the key in chat?
    ├── Yes → STOP. Tell the user:
    │         "Don't paste API keys in chat. Instead, add it to
    │          ~/.coreforged/keyring/.secrets.json before encryption,
    │          or use 'coreforged-mcp consolidate' to scan for it."
    │         DC-1: Keys must never appear in conversation context.
    └── No (key is in a file, env var, or service dashboard)
        → Run: coreforged-mcp consolidate
          The sweeper finds keys in .env files, JSON configs, and
          common credential locations. It classifies by service and
          loads them onto the KeyRing automatically.
```

## Decision Tree: Making an Authenticated API Call

```
Does keyring_list_available show the needed secret?
├── No
│   Is there a secret for this service under a different name?
│   ├── Yes → Use that secret_name
│   └── No → The key isn't on the KeyRing.
│            Guide the user through adding it (see above).
└── Yes
    Google Ads? → See "Google Ads API Calls" below. It has its own shape.
    GA4, Search Console or PageSpeed for DAM? → See "GA4, Search Console and
        PageSpeed Calls" below. They have their own shape too.
    Is the service in the known services list?
    ├── Yes → keyring_authenticated_request(
    │           service="<name>",
    │           secret_name="<name>",
    │           endpoint="<path>",
    │           method="GET|POST|PUT|DELETE"
    │         )
    └── No → Use the generic adapter:
             keyring_authenticated_request(
               service="custom",
               secret_name="<name>",
               endpoint="<path>",
               params={"base_url": "https://api.example.com",
                       "auth_type": "bearer|header|basic|query"}
             )
```

## Google Ads API Calls

A Google Ads call names the refresh token and nothing else that authenticates:

```
keyring_authenticated_request(
    service="google-ads",
    secret_name="cf-gads-refresh-token",
    method="POST",                                    # GET or POST
    endpoint="v25/customers/{customer_id}/googleAds:search",
    body={"query": "SELECT customer.id FROM customer"},
    purpose="why this call is made"
)
```

- The KeyRing sends three requests and no others. All three only read:
  - `GET {v}/customers:listAccessibleCustomers`
  - `POST {v}/customers/{customer_id}/googleAds:search`, body `{"query": "<GAQL>"}`
  - `POST {v}/customers/{login_customer_id}/googleAds:search`, body `{"query": "<GAQL>"}`

  `{v}` is a major version such as `v25`. Anything else is refused before a grant is read
  or anything is sent: every `:mutate`, any other resource or method, a GET with a body, and
  a customer ID written into the path in place of its placeholder. Changing an account
  needs a human-gated write tool, which this version doesn't have.
- The KeyRing trades the refresh token and the OAuth client for a short-lived access
  token at oauth2.googleapis.com. Only that access token goes to googleads.googleapis.com.
  It stays in the gateway's memory and is reused until a minute before it expires.
- The KeyRing fills `{customer_id}` and `{login_customer_id}` from the ring.
- When `cf-gads-login-customer-id` is on the ring and granted, every call carries it in
  the `login-customer-id` header.
- Pass no token, header, `base_url` or `auth_type`. The call is refused if you do.
- The caller needs a grant for every name the call uses. The refresh token and the OAuth
  client are always needed, and each customer ID whenever its placeholder appears.
- If the sign-in has stopped working, the result is `{"error": ..., "oauth_error": "<code>"}`.
  For `invalid_grant`, the human signs in again in their own terminal:
  `coreforged-mcp keyring oauth google-ads --grant <caller>`, adding `--testing` while the
  OAuth consent screen is in Testing.
- The ledger records the endpoint as written, placeholders and all, never the IDs.
- What comes back is Google's answer, IDs included. A plugin that shows it to a person
  masks the IDs itself.

## GA4, Search Console and PageSpeed Calls

The Digital Analytics Manager's three names each go by their own route:

| Service | secret_name | What the KeyRing does with it |
|---------|-------------|-------------------------------|
| `ga4` | `cf-ga4-credentials` | Mints a read-only GA4 token from the service account's key |
| `search-console` | `cf-gsc-credentials`, or `cf-ga4-credentials` when there is no separate key | Mints a read-only Search Console token from the service account's key |
| `pagespeed` | `cf-pagespeed-api-key` | Adds the API key to the query when it is on the ring and granted; sends the request without one otherwise |

```
keyring_authenticated_request(
    service="ga4",
    secret_name="cf-ga4-credentials",
    method="POST",
    endpoint="v1beta/properties/123456789:runReport",
    body={"dateRanges": [...], "metrics": [{"name": "sessions"}]},
    purpose="why this call is made"
)
```

- The KeyRing sends five requests and no others. All five only read:
  - `POST v1beta/properties/{property}:runReport` and `:runRealtimeReport` (GA4)
  - `POST webmasters/v3/sites/{site}/searchAnalytics/query` and `GET webmasters/v3/sites/{site}/sitemaps`
    (Search Console; `{site}` is the site URL percent-encoded whole, so `sc-domain:example.com`
    is written `sc-domain%3Aexample.com`)
  - `GET pagespeedonline/v5/runPagespeed`, with `params` url, strategy and category

  Anything else is refused before a grant is read or anything is sent.
- The KeyRing signs an assertion with the service account's key and trades it at
  oauth2.googleapis.com for an access token with one read-only scope:
  `analytics.readonly` for GA4, `webmasters.readonly` for Search Console. The key file's own
  `token_uri` is never used. Only the access token goes to analyticsdata.googleapis.com or
  www.googleapis.com. It stays in the gateway's memory and is reused until a minute before
  it expires.
- Pass no token, key, scope, header, `base_url` or `auth_type`. The call is refused if you do.
- The caller needs a grant for the name it uses. DAM's gateway runs as `dam`.
- `keyring add` checks each value's form: a service account's JSON key for the two
  credential names, and a Google Cloud API key for PageSpeed.
- The ledger records the request's shape, never a property ID, a site or a value.

## Decision Tree: Credential Health Issues

```
coreforged-mcp health reports problems?
├── CRITICAL: Store is PLAINTEXT
│   → coreforged-mcp setup --auto
├── CRITICAL: Master key missing
│   → Check ~/.coreforged/keyring/backups/ for a backup.
│     If backup exists: restore it to ~/.coreforged/keyring/.master_key
│     If no backup: the encrypted store is unrecoverable.
│     Re-consolidate credentials from source files.
├── CRITICAL: Decryption failed
│   → The store may be corrupted. Check backups/ for a recent backup.
│     If backup exists: restore both .master_key and .secrets.json from
│     the same backup timestamp.
├── CRITICAL: Secret EXPIRED
│   → Tell the user which secret expired and guide them to rotate it
│     at the service provider. Then re-consolidate.
├── WARNING: Secret expiring soon
│   → Inform the user. No action required yet.
├── WARNING: Secret not used in 90+ days
│   → May be stale. Ask the user if the service is still needed.
│     If not, it can be removed from the manifest and store.
└── WARNING: Manifest/store mismatch
    → In manifest but not store: key was declared but never added.
      Guide the user to add it.
    → In store but not manifest: key was added directly, not through
      the sweeper. Add a manifest entry for tracking.
```

## Decision Tree: Which Secret Manager to Use

```
Are you deploying to a cloud platform?
├── GCP (Cloud Run, Cloud Functions, GKE)
│   → Use GCP Secret Manager for production secrets.
│     KeyRing manages your local development credentials.
│     At deploy time, use keyring_provision to push secrets
│     to GCP Secret Manager.
├── AWS (Lambda, ECS, EC2)
│   → Use AWS Secrets Manager or SSM Parameter Store.
│     KeyRing manages local dev credentials.
│     provision pushes to AWS at deploy time.
├── Azure
│   → Use Azure Key Vault for production.
│     KeyRing handles local dev. provision syncs at deploy.
├── GitHub Actions
│   → Use GitHub Secrets for CI/CD.
│     keyring_provision can push secrets to GitHub Actions
│     secrets for automated deployments.
├── Supabase
│   → Supabase Edge Functions use env vars.
│     keyring_provision pushes to Supabase.
└── Running locally / self-hosted
    → KeyRing is your primary secret manager.
      Back up ~/.coreforged/keyring/.master_key securely.
      The encrypted store can live in version control
      (the .master_key must NOT).
```

## Decision Tree: Key Rotation

```
Why are you rotating?
├── Routine rotation (security hygiene)
│   → coreforged-mcp rotate-key
│     This rotates the MASTER encryption key, not individual API keys.
│     Individual API keys are rotated at their service provider.
├── Suspected compromise of master key
│   → coreforged-mcp rotate-key (immediate)
│     Then rotate all individual API keys at their providers.
│     The old master key backup should be securely deleted.
├── Suspected compromise of individual key
│   → Rotate the key at the service provider.
│     Run coreforged-mcp consolidate to pick up the new key.
│     The old key in the store is overwritten.
└── Moving to a new machine
    → Copy ~/.coreforged/keyring/ to the new machine.
      Both .master_key and .secrets.json must travel together.
      Do NOT copy one without the other.
```

## Troubleshooting

### "Secret not found in store"

1. Run `keyring_list_available` — is the secret listed?
2. If not, run `coreforged-mcp scan` — does the sweeper find it?
3. If the sweeper finds it, run `coreforged-mcp consolidate` to load it.
4. If the sweeper doesn't find it, the key isn't in a standard location.
   Ask the user where it is.

### "Agent does not have permission"

1. Check `~/.coreforged/keyring/permissions.json`.
2. The `_default` key lists what all agents can access.
3. Add the agent's ID to the permissions file, or add the secret to `_default`.

### "is not marked custom", "has no host binding" or "is not in ... host binding"

1. A service KeyRing doesn't know needs a custom secret bound to the host in `base_url`. This one isn't.
2. Tell the user which secret and which host, and ask whether to bind it.
3. If they agree, run `coreforged-mcp keyring bind SECRET api.example.com --custom`.

### "Invalid signature — store may be corrupted"

1. The master key doesn't match the encrypted store.
2. Check `~/.coreforged/keyring/backups/` for timestamped backups.
3. Restore a matching pair (key + store from same timestamp).
4. If no backups exist, re-consolidate from source credential files.

### "Identity verification required"

1. The tool requires agent identity verification.
2. Run `coreforged-mcp claim <shard>` with the shard from the activation page.
3. Or provide `did` or `agentmail_inbox` parameters for cryptographic verification.

## What KeyRing Is Not

- Not a replacement for cloud secret managers in production. It manages local
  development credentials and pushes to production secret stores at deploy time.
- Not a password manager for humans. It's agent infrastructure.
- Not a monitoring tool. It manages credentials; the tools that use those
  credentials do the actual work (analytics, API calls, deployments).

## Related CoreForged Products

KeyRing manages your API keys. These products use them:

- **Digital Analytics Bundle** — GA4, GTM, Search Console. Your analytics keys are
  managed; now see what they reveal.
- **SEO Bundle** — Technical SEO, content optimization, keyword tracking. Uses
  Search Console and third-party SEO API credentials from your KeyRing.
- **Paid Keywords Bundle** — Google Ads, Microsoft Bing campaign management.
  Ad platform credentials from your KeyRing power automated campaign work.

Browse all products: https://coreforged.com/products
