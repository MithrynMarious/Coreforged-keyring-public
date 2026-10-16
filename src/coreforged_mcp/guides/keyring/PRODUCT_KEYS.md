# Which keys each product can use

Several CoreForged products can run in one gateway. Each of them uses only the keys granted to it. This page sets out
how the gateway and the KeyRing keep the products' keys apart, and where that stops.

The KeyRing grants each key to a name, its principal. A product's keys are granted to the product's principal, as in
`coreforged-mcp keyring add <name> --grant dam`.

## The rules

1. **Each product has one principal of its own, and it is fixed.** Digital Analytics Manager's is `dam` and Paid Media
   Manager's is `pmm`.
   - A product's principal is never `admin`, `_admin`, `default` or `_default`, and no two products share one.
   - `caller_aliases.json` never maps a product's principal to another name, nor another name to it. An entry that
     tries is ignored.
   - A product's principal with no entry of its own in the grants has no grants. It never falls back to the
     `_default` entry.
2. **A product's tools run as its principal.** The gateway wraps each tool a product brings as it docks the product.
   While the tool runs, the KeyRing serves that product's principal and no other.
3. **The first tool called decides.** When one product's tool calls another product's code, or calls another
   product's tool through the gateway, all of it runs as the first product. It can't reach the other product's keys.
4. **Outside a tool call there is no principal and no key.** Code a product runs as it loads, a thread it starts, and a
   callback that runs outside any tool call can use no key.
5. **The KeyRing's own tools carry no product's keys.**
   - A gateway started without a loadout docks the products claimed and installed on this computer. There, the
     KeyRing's own tools, such as `keyring_list_available` and `keyring_authenticated_request`, run as no principal,
     whatever `COREFORGED_CALLER` or `KEYRING_DEFAULT_CALLER` say, so they can use no key.
   - Only a gateway started with a loadout, by `coreforged-mcp run --loadout <name>` or by an entry that
     `coreforged-mcp init --loadout <name>` wrote, runs them as the caller its launch names.
   - `coreforged_status` says which of the two applies.
   - A product's keys are used through that product's own tools.
6. **A product's principal works only while the product is docked.** When a product undocks, the KeyRing stops serving
   its principal at once, including to anything the product left running.
7. **The checkout ledger names who, through what.** Each line in `~/.coreforged/keyring/checkout_ledger.jsonl` for a
   key used or refused names:
   - the principal (`agent`), or none;
   - the tool whose call it was (`tool`);
   - where the principal came from (`principal_from`): the product's tool (`wrapper`), the loadout the gateway
     started with (`loadout`), or nowhere (`none`).

   A line also marks each product's principal as the product docks (`docked`) and undocks (`undocked`), so the ledger
   shows when each principal could be used.
8. **What this keeps apart, and what it doesn't.**
   - It keeps each product's keys out of the other products' code. An agent reaches a product's keys only through that
     product's own tools.
   - It doesn't stop code that runs as the computer's own user. Such code can read the KeyRing's files directly, so
     install products only from CoreForged.
   - It doesn't contain a product that changes something every product in the gateway shares, such as switching off
     certificate checks for every connection. Reviewing each product's code before it ships is what catches that.
