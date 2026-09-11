# KeyRing Notes by CoreForged

> Living documentation for your API keys. Agents append what they learn.
> Humans review and prune. Each section is anchored to a service on your ring.
>
> **How this works:**
> - `coreforged-mcp consolidate` creates blank sections for each discovered service
> - As agents use keys, they record what worked, what didn't, and what to watch for
> - `keyring_usage(service="supabase")` queries this file + the skeleton recipes
> - This file is append-only — consolidate adds new sections but never edits yours
>
> **To add notes manually:** find the service section below and fill in the blanks.
> If your service isn't listed, run `coreforged-mcp consolidate` to add it.

---

<!-- TEMPLATE: copy this block for new services -->
<!-- ## {Service Name}: {key-name} {#service-slug}
**Keys on ring:** (filled by consolidate)

### What Works
(Record successful API call patterns, curl commands, SDK usage here)

### Gotchas
(Record surprises, misconfigurations, error patterns, key-type confusion here)

### What Doesn't Work
(Record failed approaches so future agents don't repeat them)

--- -->
